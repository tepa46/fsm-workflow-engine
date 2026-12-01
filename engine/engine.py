"""Синхронное исполнение команд 3-1-1 поверх загруженных моделей."""

from collections.abc import Mapping
from dataclasses import replace
from types import MappingProxyType
from uuid import uuid4

from audit import AuditLog
from conditions import ConditionEvaluator
from models import Command, CustomValue, LogEntry, ObjectId, ProcessInstance, ProcessTemplate, User


class _Rejected(Exception):
    """Корректная команда, которую нельзя выполнить в текущем состоянии."""


class ProcessEngine:
    def __init__(
        self,
        objects: Mapping[ObjectId, CustomValue],
        users: Mapping[str, User],
        templates: Mapping[str, ProcessTemplate],
        *,
        evaluator: ConditionEvaluator | None = None,
        audit: AuditLog | None = None,
    ) -> None:
        self._objects = dict(objects)
        self._users = dict(users)
        self._templates = dict(templates)
        self._evaluator = evaluator if evaluator is not None else ConditionEvaluator()
        self._audit = audit
        self._instances: dict[ObjectId, ProcessInstance] = {}

    @property
    def instances(self) -> Mapping[ObjectId, ProcessInstance]:
        return MappingProxyType(self._instances)

    def execute(self, command: Command) -> LogEntry:
        """Обработать команду, при наличии журнала записать её результат."""
        object_id = command.object_id if isinstance(command.object_id, str) else None
        instance = self._instances.get(object_id) if object_id is not None else None
        before = instance.state.id if instance is not None else None

        next_instance = None
        reason = None
        try:
            next_instance = self._prepare_instance(command, instance)
            result = "accepted"
        except _Rejected as error:
            result = "rejected"
            reason = str(error)
        except Exception as error:
            result = "error"
            reason = str(error) or type(error).__name__

        raw = {"type": command.type, "user": command.user_id, "object": command.object_id}
        if command.action_id is not None:
            raw["action"] = command.action_id
        entry = LogEntry(
            id=uuid4().hex,
            entry_type="command",
            result=result,
            command=raw,
            user=command.user_id,
            object_id=object_id,
            state_before=before,
            state_after=next_instance.state.id if next_instance is not None else before,
            reason=reason,
        )
        if self._audit is not None:
            self._audit.record(entry)
        if next_instance is not None:
            self._instances[command.object_id] = next_instance
        return entry

    def _prepare_instance(self, command: Command, instance: ProcessInstance | None) -> ProcessInstance:
        if command.type not in ("start", "action"):
            raise ValueError(f"Неизвестная команда {command.type!r}")
        if not isinstance(command.user_id, str) or not command.user_id:
            raise ValueError("Команда требует идентификатор пользователя")
        if not isinstance(command.object_id, str) or not command.object_id:
            raise ValueError("Команда требует идентификатор объекта")
        action_id = command.action_id
        user = self._users.get(command.user_id)
        if user is None:
            raise _Rejected(f"Неизвестный пользователь {command.user_id!r}")
        obj = self._objects.get(command.object_id)
        if obj is None:
            raise _Rejected(f"Неизвестный объект {command.object_id!r}")

        if command.type == "start":
            if action_id is not None:
                raise ValueError("Команда start не принимает идентификатор действия")
            return self._start(obj, user, instance)
        if not isinstance(action_id, str) or not action_id:
            raise ValueError("Команда action требует идентификатор действия")
        if instance is None:
            raise _Rejected("Процесс ещё не запущен")
        return self._act(instance, user, action_id)

    def _start(
        self, obj: CustomValue, user: User, instance: ProcessInstance | None,
    ) -> ProcessInstance:
        if instance is not None:
            raise _Rejected("Процесс уже запущен")
        template = self._templates.get(obj.type.id)
        if template is None:
            raise _Rejected(f"Для класса {obj.type.id!r} отсутствует шаблон процесса")
        self._require_role(user, template.create_roles)
        return ProcessInstance(obj, template, template.initial_state)

    def _act(self, instance: ProcessInstance, user: User, action_id: str) -> ProcessInstance:
        if instance.state.is_final:
            raise _Rejected("Процесс завершён")
        self._require_role(user, instance.state.roles)

        chosen = None
        has_candidate = False
        for transition in instance.template.transitions:
            if (
                transition.from_state.id != instance.state.id
                or transition.on_event is not None
                or transition.action is None
                or transition.action.id != action_id
            ):
                continue
            has_candidate = True
            if transition.condition and not self._evaluator.evaluate(transition.condition, instance.obj):
                continue
            if chosen is not None:
                raise ValueError(f"Неоднозначный переход по действию {action_id!r}")
            chosen = transition

        if chosen is None:
            if has_candidate:
                raise _Rejected(f"Условия перехода для действия {action_id!r} не выполнены")
            raise _Rejected(f"Действие {action_id!r} недоступно в состоянии {instance.state.id!r}")
        return replace(instance, state=chosen.to_state, last_action=action_id)

    @staticmethod
    def _require_role(user: User, allowed_roles: frozenset[str]) -> None:
        if user.roles.isdisjoint(allowed_roles):
            roles = ", ".join(sorted(allowed_roles))
            raise _Rejected(f"Требуется одна из ролей ({roles})" if roles else "Нет разрешённых ролей")
