from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path
import threading
from typing import Any

from ..audit import AuditLog, JsonLinesLog, LogEntry, MemoryLog
from ..engine import (
    Action,
    ProcessEngine,
    ProcessInstance,
    ProcessService,
    ProcessTemplate,
    Role,
    RunActionCommand,
    StartProcessCommand,
    State,
    User,
)
from ..evaluation import ConditionEvaluator
from ..objects import CustomValue, ListType, ObjectId, Value
from ..parser import ConfigParseError, ParsedConfig, load_config, load_config_yaml


class _CompositeAuditLog:
    """Записывает результат в несколько журналов."""

    def __init__(self, sinks: list[AuditLog]) -> None:
        self._sinks = sinks

    def record(self, entry: LogEntry) -> None:
        for sink in self._sinks:
            sink.record(entry)


@dataclass(frozen=True)
class ActionAvailability:
    action: Action
    allowed_by_role: bool
    has_transition_from_state: bool
    condition_met: bool
    target_states: tuple[str, ...]
    reason: str | None = None

    @property
    def executable(self) -> bool:
        return self.allowed_by_role and self.has_transition_from_state and self.condition_met


@dataclass(frozen=True)
class ObjectSummary:
    object_id: ObjectId
    class_id: str
    class_title: str
    has_template: bool
    template_id: str | None
    running: bool
    state_id: str | None
    state_title: str | None
    is_final: bool
    last_action: str | None
    values: dict[str, Any]
    links: dict[str, list[str]]


class WorkflowSession:
    """Единый фасад сессии для CLI/TUI и будущего Web-интерфейса."""

    def __init__(
        self,
        config: ParsedConfig,
        *,
        config_path: str | Path | None = None,
        audit_log_path: str | Path | None = None,
        evaluator: ConditionEvaluator | None = None,
    ) -> None:
        self._lock = threading.RLock()
        self._config_path = Path(config_path) if config_path is not None else None
        self._audit_log_path = Path(audit_log_path) if audit_log_path is not None else None
        self._evaluator = evaluator if evaluator is not None else ConditionEvaluator()

        self.apply_config(config)

    @classmethod
    def from_yaml(
        cls,
        path: str | Path,
        *,
        audit_log_path: str | Path | None = None,
        evaluator: ConditionEvaluator | None = None,
    ) -> WorkflowSession:
        evaluator = evaluator if evaluator is not None else ConditionEvaluator()
        cfg = load_config_yaml(path, condition_config=evaluator.config)
        return cls(cfg, config_path=path, audit_log_path=audit_log_path, evaluator=evaluator)

    @classmethod
    def from_dict(
        cls,
        data: Mapping[str, Any],
        *,
        audit_log_path: str | Path | None = None,
        evaluator: ConditionEvaluator | None = None,
    ) -> WorkflowSession:
        evaluator = evaluator if evaluator is not None else ConditionEvaluator()
        cfg = load_config(data, condition_config=evaluator.config)
        return cls(cfg, config_path=None, audit_log_path=audit_log_path, evaluator=evaluator)

    @property
    def config(self) -> ParsedConfig:
        with self._lock:
            return self._config

    @property
    def users(self) -> Mapping[str, User]:
        with self._lock:
            return self._config.users

    @property
    def roles(self) -> Mapping[str, Role]:
        with self._lock:
            return self._config.roles

    @property
    def objects(self) -> Mapping[ObjectId, CustomValue]:
        with self._lock:
            return self._config.objects

    @property
    def instances(self) -> Mapping[ObjectId, ProcessInstance]:
        with self._lock:
            return self._engine.instances

    @property
    def entries(self) -> list[LogEntry]:
        with self._lock:
            return list(self._memory_log.entries)

    def apply_config(self, config: ParsedConfig) -> None:
        with self._lock:
            self._config = config
            self._memory_log = MemoryLog()
            logger: AuditLog = self._memory_log

            if self._audit_log_path is not None:
                logger = _CompositeAuditLog([JsonLinesLog(self._audit_log_path), self._memory_log])

            self._engine = ProcessEngine(
                objects=self._config.objects,
                users=self._config.users,
                templates=self._config.templates,
                evaluator=self._evaluator,
            )
            self._process_service = ProcessService(logger=logger)

    def reset(self) -> None:
        """Сбрасывает все запущенные экземпляры процессов и журнал в памяти."""
        with self._lock:
            self.apply_config(self._config)

    def reload_yaml(self, path: str | Path | None = None) -> None:
        """Перечитывает YAML-конфигурацию с нуля."""
        with self._lock:
            target = Path(path) if path is not None else self._config_path
            if target is None:
                raise ConfigParseError("Путь к YAML-конфигурации не задан")
            self._config_path = target
            fresh = load_config_yaml(target, condition_config=self._evaluator.config)
            self.apply_config(fresh)

    def start_process(self, user_id: str, object_id: str | ObjectId) -> LogEntry:
        with self._lock:
            command = StartProcessCommand(
                receiver=self._engine,
                user_id=user_id,
                object_id=ObjectId(str(object_id)),
            )

            self._process_service.set_command(command)

            return self._process_service.execute_command()

    def run_action(self, user_id: str, object_id: str | ObjectId, action_id: str) -> LogEntry:
        with self._lock:
            command = RunActionCommand(
                receiver=self._engine,
                user_id=user_id,
                object_id=ObjectId(str(object_id)),
                action_id=action_id,
            )

            self._process_service.set_command(command)

            return self._process_service.execute_command()

    def can_start(self, user_id: str, object_id: str | ObjectId) -> tuple[bool, str | None]:
        with self._lock:
            oid = ObjectId(str(object_id))
            user = self._config.users.get(user_id)
            if user is None:
                return False, f"Неизвестный пользователь {user_id!r}"
            obj = self._config.objects.get(oid)
            if obj is None:
                return False, f"Неизвестный объект {oid!r}"
            if oid in self._engine.instances:
                return False, "Процесс уже запущен"
            tpl = self._config.templates.get(obj.type.id)
            if tpl is None:
                return False, f"Нет шаблона процесса для класса {obj.type.id!r}"
            if tpl.create_roles and user.roles.isdisjoint(tpl.create_roles):
                return False, f"Нужна роль: {', '.join(sorted(tpl.create_roles))}"
            return True, None

    def list_actions(self, user_id: str, object_id: str | ObjectId) -> list[ActionAvailability]:
        with self._lock:
            oid = ObjectId(str(object_id))
            inst = self._engine.instances.get(oid)
            if inst is None:
                return []
            user = self._config.users.get(user_id)
            current_state: State = inst.state
            tpl: ProcessTemplate = inst.template

            role_ok = True
            role_reason: str | None = None
            if current_state.is_final:
                role_ok = False
                role_reason = "Процесс завершён"
            elif user is None:
                role_ok = False
                role_reason = f"Неизвестный пользователь {user_id!r}"
            elif current_state.roles and user.roles.isdisjoint(current_state.roles):
                role_ok = False
                role_reason = f"Нужна роль: {', '.join(sorted(current_state.roles))}"

            result: list[ActionAvailability] = []
            for act_id, act in tpl.actions.items():
                matching_transitions = [
                    tr
                    for tr in tpl.transitions
                    if tr.from_state.id == current_state.id
                    and tr.on_event is None
                    and tr.action is not None
                    and tr.action.id == act_id
                ]
                has_tr = len(matching_transitions) > 0
                valid_transitions = [
                    tr
                    for tr in matching_transitions
                    if self._evaluator.evaluate(tr.condition, inst.obj)
                ]
                cond_ok = has_tr and len(valid_transitions) > 0
                targets = tuple(dict.fromkeys(tr.to_state.id for tr in (valid_transitions or matching_transitions)))

                reason: str | None = None
                if not role_ok:
                    reason = role_reason
                elif not has_tr:
                    reason = "Недоступно в текущем состоянии"
                elif not cond_ok:
                    reason = "Условия перехода не выполнены"

                result.append(
                    ActionAvailability(
                        action=act,
                        allowed_by_role=role_ok,
                        has_transition_from_state=has_tr,
                        condition_met=cond_ok,
                        target_states=targets,
                        reason=reason,
                    )
                )
            return result

    def describe_object(self, object_id: str | ObjectId) -> ObjectSummary:
        with self._lock:
            oid = ObjectId(str(object_id))
            obj = self._config.objects.get(oid)
            if obj is None:
                raise KeyError(f"Неизвестный объект {oid!r}")
            tpl = self._config.templates.get(obj.type.id)
            inst = self._engine.instances.get(oid)

            rendered_values: dict[str, Any] = {
                key: _serialize_value(val) for key, val in obj.value.items()
            }
            rendered_links = {
                link_name: [str(t) for t in targets] for link_name, targets in obj.links.items()
            }

            return ObjectSummary(
                object_id=oid,
                class_id=obj.type.id,
                class_title=obj.type.title,
                has_template=tpl is not None,
                template_id=tpl.id if tpl is not None else None,
                running=inst is not None,
                state_id=inst.state.id if inst is not None else None,
                state_title=inst.state.title if inst is not None else None,
                is_final=inst.state.is_final if inst is not None else False,
                last_action=inst.last_action if inst is not None else None,
                values=rendered_values,
                links=rendered_links,
            )

    def snapshot(self) -> dict[str, Any]:
        """Сериализуемый снимок состояния сессии для TUI и будущего Web API."""
        with self._lock:
            return {
                "users": [
                    {"id": u.id, "name": u.name, "roles": sorted(u.roles)}
                    for u in self._config.users.values()
                ],
                "objects": [
                    {
                        "id": str(summary.object_id),
                        "class_id": summary.class_id,
                        "class_title": summary.class_title,
                        "has_template": summary.has_template,
                        "template_id": summary.template_id,
                        "running": summary.running,
                        "state_id": summary.state_id,
                        "state_title": summary.state_title,
                        "is_final": summary.is_final,
                        "last_action": summary.last_action,
                        "values": summary.values,
                        "links": summary.links,
                    }
                    for summary in (self.describe_object(oid) for oid in self._config.objects)
                ],
                "logs": [
                    {
                        "id": e.id,
                        "entry_type": e.entry_type,
                        "result": e.result,
                        "user": e.user,
                        "object_id": e.object_id,
                        "state_before": e.state_before,
                        "state_after": e.state_after,
                        "reason": e.reason,
                        "command": dict(e.command) if e.command is not None else None,
                    }
                    for e in self._memory_log.entries
                ],
            }


def _serialize_value(val: Value) -> Any:
    if isinstance(val, CustomValue):
        return {
            "object_id": str(val.id),
            "class_id": val.type.id,
            "values": {k: _serialize_value(v) for k, v in val.value.items()},
        }
    if isinstance(val.type, ListType) and isinstance(val.value, tuple):
        return [_serialize_value(item) for item in val.value]
    if isinstance(val.value, Decimal):
        return str(val.value)
    return val.value
