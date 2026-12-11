from __future__ import annotations

from collections.abc import Mapping
from decimal import Decimal
from pathlib import Path
import threading
from typing import Any

from ..audit import AuditLog, CompositeAuditLog, JsonLinesLog, LogEntry, MemoryLog
from ..domain.configuration import ParsedConfig
from ..domain.objects import CustomValue, ListValue, ObjectId, Value
from ..domain.processes import ProcessInstance, Role, User
from ..engine import (
    ActionPreview,
    CanStartCommand,
    ListActionsCommand,
    ListInstancesCommand,
    ListObjectsCommand,
    ProcessService,
    RunActionCommand,
    StartProcessCommand,
    UpdateParameterCommand,
)
from ..evaluation import ConditionEvaluator
from ..parser import ConfigParseError, load_config, load_config_yaml
from .views import ObjectSummary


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
            return self._process_service.execute(ListObjectsCommand()).objects

    @property
    def instances(self) -> Mapping[ObjectId, ProcessInstance]:
        with self._lock:
            return self._process_service.execute(ListInstancesCommand()).instances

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
                logger = CompositeAuditLog(JsonLinesLog(self._audit_log_path), self._memory_log)

            self._process_service = ProcessService(
                objects=self._config.objects,
                users=self._config.users,
                templates=self._config.templates,
                evaluator=self._evaluator,
                logger=logger,
            )

    def reset(self) -> None:
        """Восстанавливает объекты из конфигурации и сбрасывает процессы и журнал в памяти."""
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
            return self._process_service.execute(
                StartProcessCommand(user_id=user_id, object_id=ObjectId(str(object_id))),
            )

    def run_action(
        self, user_id: str, object_id: str | ObjectId, action_id: str, *, metadata: Mapping[str, str] | None = None,
    ) -> LogEntry:
        with self._lock:
            return self._process_service.execute(
                RunActionCommand(
                    user_id=user_id, object_id=ObjectId(str(object_id)), action_id=action_id, metadata=metadata,
                ),
            )

    def update_parameter(
        self, user_id: str, object_id: str | ObjectId, parameter_id: str, value: object,
        *, metadata: Mapping[str, str] | None = None,
    ) -> LogEntry:
        with self._lock:
            return self._process_service.execute(
                UpdateParameterCommand(
                    user_id=user_id, object_id=ObjectId(str(object_id)), parameter_id=parameter_id, value=value,
                    metadata=metadata,
                ),
            )

    def can_start(self, user_id: str, object_id: str | ObjectId) -> tuple[bool, str | None]:
        with self._lock:
            result = self._process_service.execute(
                CanStartCommand(user_id=user_id, object_id=ObjectId(str(object_id))),
            )
            return result.allowed, result.reason

    def list_actions(self, user_id: str, object_id: str | ObjectId) -> list[ActionPreview]:
        with self._lock:
            result = self._process_service.execute(
                ListActionsCommand(user_id=user_id, object_id=ObjectId(str(object_id))),
            )
            return list(result.actions)

    def describe_object(self, object_id: str | ObjectId) -> ObjectSummary:
        with self._lock:
            return self._describe_object(ObjectId(str(object_id)), self.instances, self.objects)

    def _describe_object(
        self, oid: ObjectId, instances: Mapping[ObjectId, ProcessInstance], objects: Mapping[ObjectId, CustomValue],
    ) -> ObjectSummary:
        obj = objects.get(oid)
        if obj is None:
            raise KeyError(f"Неизвестный объект {oid!r}")
        tpl = self._config.templates.get(obj.type.id)
        inst = instances.get(oid)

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
            instances = self.instances
            objects = self.objects
            summaries = (self._describe_object(oid, instances, objects) for oid in objects)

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
                    for summary in summaries
                ],
                "logs": [entry.to_dict() for entry in self._memory_log.entries],
            }


def _serialize_value(val: Value) -> Any:
    if isinstance(val, CustomValue):
        return {
            "object_id": str(val.id),
            "class_id": val.type.id,
            "values": {k: _serialize_value(v) for k, v in val.value.items()},
        }
    if isinstance(val, ListValue):
        return [_serialize_value(item) for item in val.value]
    if isinstance(val.value, Decimal):
        return str(val.value)
    return val.value
