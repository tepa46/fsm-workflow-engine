"""Исполнение переходов и хранение экземпляров процессов."""

from collections.abc import Callable, Mapping
from dataclasses import replace
from functools import partial
from types import MappingProxyType

from ..models import (
    CustomValue,
    ObjectId,
    ProcessInstance,
    ProcessTemplate,
    Transition,
    User,
)
from .conditions import ConditionEvaluator
from .results import AcceptedResult, ErrorResult, RejectedResult, OperationResult


class _OperationRejected(Exception):
    """Корректная команда, которую нельзя выполнить в текущем состоянии."""


class ProcessEngine:
    def __init__(
        self,
        *,
        objects: Mapping[ObjectId, CustomValue],
        users: Mapping[str, User],
        templates: Mapping[str, ProcessTemplate],
        evaluator: ConditionEvaluator,
    ) -> None:
        self._objects = dict(objects)
        self._users = dict(users)
        self._templates = dict(templates)
        self._evaluator = evaluator
        self._instances: dict[ObjectId, ProcessInstance] = {}

    @property
    def instances(self) -> Mapping[ObjectId, ProcessInstance]:
        return MappingProxyType(self._instances)

    def start(self, *, user_id: str, object_id: ObjectId) -> OperationResult:
        return self._execute(
            operation="start",
            user_id=user_id,
            object_id=object_id,
            prepare=self._start,
        )

    def act(self, *, user_id: str, object_id: ObjectId, action_id: str) -> OperationResult:
        return self._execute(
            operation="action",
            user_id=user_id,
            object_id=object_id,
            action_id=action_id,
            prepare=partial(self._act, action_id=action_id),
        )

    def _execute(
        self,
        *,
        operation: str,
        user_id: str,
        object_id: ObjectId,
        prepare: Callable[[str, ObjectId, ProcessInstance | None], ProcessInstance],
        action_id: str | None = None,
    ) -> OperationResult:
        instance = self._instances.get(object_id) if isinstance(object_id, str) else None
        state_before = instance.state.id if instance is not None else None
        state_after = state_before
        result_type: type[OperationResult]

        try:
            next_instance = prepare(user_id, object_id, instance)
        except _OperationRejected as error:
            result_type = RejectedResult
            reason = str(error)
        except Exception as error:
            result_type = ErrorResult
            reason = str(error) or type(error).__name__
        else:
            state_after = next_instance.state.id
            self._instances[object_id] = next_instance
            result_type = AcceptedResult
            reason = None

        return result_type(
            operation=operation,
            user_id=user_id,
            object_id=object_id,
            state_before=state_before,
            state_after=state_after,
            reason=reason,
            action_id=action_id,
        )

    def _start(
        self,
        user_id: str,
        object_id: ObjectId,
        instance: ProcessInstance | None,
    ) -> ProcessInstance:
        user, obj = self._resolve_command_targets(user_id, object_id)

        if instance is not None:
            raise _OperationRejected("Процесс уже запущен")

        template = self._templates.get(obj.type.id)
        if template is None:
            raise _OperationRejected(f"Для класса {obj.type.id!r} отсутствует шаблон процесса")

        self._require_role(user, template.create_roles)

        return ProcessInstance(obj, template, template.initial_state)

    def _act(
        self,
        user_id: str,
        object_id: ObjectId,
        instance: ProcessInstance | None,
        *,
        action_id: str,
    ) -> ProcessInstance:
        user, _ = self._resolve_command_targets(user_id, object_id)

        if not isinstance(action_id, str) or not action_id:
            raise ValueError("Команда action требует идентификатор действия")

        if instance is None:
            raise _OperationRejected("Процесс ещё не запущен")

        if instance.state.is_final:
            raise _OperationRejected("Процесс завершён")

        self._require_role(user, instance.state.roles)

        transition = self._select_transition(instance, action_id)

        return replace(instance, state=transition.to_state, last_action=action_id)

    def _select_transition(self, instance: ProcessInstance, action_id: str) -> Transition:
        state_id = instance.state.id
        candidates = instance.template.transitions_for(state_id, action_id)

        if not candidates:
            raise _OperationRejected(f"Действие {action_id!r} недоступно в состоянии {state_id!r}")

        selected = None

        for transition in candidates:
            if transition.condition and not self._evaluator.evaluate(transition.condition, instance.obj):
                continue

            if selected is not None:
                raise ValueError(f"Неоднозначный переход по действию {action_id!r}")

            selected = transition

        if selected is None:
            raise _OperationRejected(f"Условия перехода для действия {action_id!r} не выполнены")

        return selected

    def _resolve_command_targets(self, user_id: str, object_id: ObjectId) -> tuple[User, CustomValue]:
        if not isinstance(user_id, str) or not user_id:
            raise ValueError("Команда требует идентификатор пользователя")

        if not isinstance(object_id, str) or not object_id:
            raise ValueError("Команда требует идентификатор объекта")

        user = self._users.get(user_id)
        if user is None:
            raise _OperationRejected(f"Неизвестный пользователь {user_id!r}")

        obj = self._objects.get(object_id)
        if obj is None:
            raise _OperationRejected(f"Неизвестный объект {object_id!r}")

        return user, obj

    @staticmethod
    def _require_role(user: User, allowed_roles: frozenset[str]) -> None:
        if user.roles.isdisjoint(allowed_roles):
            roles = ", ".join(sorted(allowed_roles))
            raise _OperationRejected(f"Требуется одна из ролей ({roles})" if roles else "Нет разрешённых ролей")
