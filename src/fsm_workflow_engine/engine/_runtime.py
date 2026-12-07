"""Исполнение переходов и хранение экземпляров процессов."""

from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass, replace
from decimal import Decimal
from functools import cache, partial
from types import MappingProxyType

from ..domain.objects import DECIMAL, CustomValue, GroundType, GroundValue, ListValue, ObjectId, Value
from ..domain.processes import ProcessEvent, ProcessInstance, ProcessTemplate, Transition, User
from ..evaluation import ConditionEvaluator
from .results import (
    AcceptedResult,
    ActionPreview,
    CanStartResult,
    ErrorResult,
    ListActionsResult,
    OperationKind,
    OperationResult,
    ParameterChange,
    RejectedResult,
)


class _OperationRejected(Exception):
    """Корректная команда, которую нельзя выполнить в текущем состоянии."""


@dataclass(frozen=True)
class _PreparedOperation:
    instance: ProcessInstance | None
    events: tuple[ProcessEvent, ...] = ()
    objects: dict[ObjectId, CustomValue] | None = None
    parameter_change: ParameterChange | None = None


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

    @property
    def objects(self) -> Mapping[ObjectId, CustomValue]:
        return MappingProxyType(self._objects)

    def start(self, *, user_id: str, object_id: ObjectId) -> OperationResult:
        return self._execute(
            operation="start",
            user_id=user_id,
            object_id=object_id,
            prepare=partial(self._start, user_id, object_id),
        )

    def act(self, *, user_id: str, object_id: ObjectId, action_id: str) -> OperationResult:
        return self._execute(
            operation="action",
            user_id=user_id,
            object_id=object_id,
            action_id=action_id,
            prepare=partial(self._act, user_id, object_id, action_id=action_id),
        )

    def update_parameter(
        self, *, user_id: str, object_id: ObjectId, parameter_id: str, value: object,
    ) -> OperationResult:
        return self._execute(
            operation="update_parameter",
            user_id=user_id,
            object_id=object_id,
            parameter_id=parameter_id if isinstance(parameter_id, str) else None,
            prepare=partial(self._update_parameter, user_id, object_id, parameter_id=parameter_id, value=value),
        )

    def deliver(self, event: ProcessEvent) -> OperationResult:
        return self._execute(
            operation="event",
            user_id=None,
            object_id=event.recipient,
            prepare=partial(self._receive, event),
        )

    def can_start(self, *, user_id: str, object_id: ObjectId) -> CanStartResult:
        try:
            self._start(user_id, object_id, self._instances.get(object_id))
        except (_OperationRejected, ValueError) as error:
            return CanStartResult(allowed=False, reason=str(error))

        return CanStartResult(allowed=True)

    def list_actions(self, *, user_id: str, object_id: ObjectId) -> ListActionsResult:
        instance = self._instances.get(object_id)

        if instance is None:
            return ListActionsResult(actions=())

        allowed_by_role = False
        access_error = None
        try:
            user, _ = self._resolve_command_targets(user_id, object_id)
            allowed_by_role = not user.roles.isdisjoint(instance.state.roles)
            self._require_action_access(user, instance)
        except (_OperationRejected, ValueError) as error:
            access_error = str(error)

        actions = tuple(
            self._preview_action(instance, action_id, allowed_by_role=allowed_by_role, access_error=access_error)
            for action_id in instance.template.actions
        )
        return ListActionsResult(actions=actions)

    def _execute(
        self,
        *,
        operation: OperationKind,
        user_id: str | None,
        object_id: ObjectId,
        prepare: Callable[[ProcessInstance | None], _PreparedOperation],
        action_id: str | None = None,
        parameter_id: str | None = None,
    ) -> OperationResult:
        instance = self._instances.get(object_id) if isinstance(object_id, str) else None
        state_before = instance.state.id if instance is not None else None
        failure: type[RejectedResult] | type[ErrorResult]

        try:
            prepared = prepare(instance)
        except _OperationRejected as error:
            failure = RejectedResult
            reason = str(error)
        except Exception as error:
            failure = ErrorResult
            reason = str(error) or type(error).__name__
        else:
            if prepared.objects is not None:
                self._objects = prepared.objects
                for oid, running in self._instances.items():
                    obj = self._objects[oid]
                    if obj is not running.obj:
                        self._instances[oid] = replace(running, obj=obj)
            elif prepared.instance is not None:
                self._instances[object_id] = prepared.instance
            return AcceptedResult(
                operation=operation,
                user_id=user_id,
                object_id=object_id,
                state_before=state_before,
                state_after=prepared.instance.state.id if prepared.instance is not None else None,
                action_id=action_id,
                parameter_id=parameter_id,
                events=prepared.events,
                parameter_change=prepared.parameter_change,
            )

        return failure(
            operation=operation,
            user_id=user_id,
            object_id=object_id,
            state_before=state_before,
            state_after=state_before,
            reason=reason,
            action_id=action_id,
            parameter_id=parameter_id,
        )

    def _start(
        self,
        user_id: str,
        object_id: ObjectId,
        instance: ProcessInstance | None,
    ) -> _PreparedOperation:
        user, obj = self._resolve_command_targets(user_id, object_id)

        if instance is not None:
            raise _OperationRejected("Процесс уже запущен")

        template = self._templates.get(obj.type.id)
        if template is None:
            raise _OperationRejected(f"Для класса {obj.type.id!r} отсутствует шаблон процесса")

        self._require_role(user, template.create_roles)

        return _PreparedOperation(ProcessInstance(obj, template, template.initial_state))

    def _act(
        self,
        user_id: str,
        object_id: ObjectId,
        instance: ProcessInstance | None,
        *,
        action_id: str,
    ) -> _PreparedOperation:
        user, _ = self._resolve_command_targets(user_id, object_id)

        if not isinstance(action_id, str) or not action_id:
            raise ValueError("Команда action требует идентификатор действия")

        if instance is None:
            raise _OperationRejected("Процесс ещё не запущен")

        self._require_action_access(user, instance)

        candidates = instance.template.transitions_for(instance.state.id, action_id)
        if not candidates:
            raise _OperationRejected(f"Действие {action_id!r} недоступно в состоянии {instance.state.id!r}")

        transition = self._select_transition(
            instance, candidates, f"действию {action_id!r}", f"Условия перехода для действия {action_id!r} не выполнены",
        )
        return self._apply_transition(instance, transition, action_id)

    def _update_parameter(
        self,
        user_id: str,
        object_id: ObjectId,
        instance: ProcessInstance | None,
        *,
        parameter_id: str,
        value: object,
    ) -> _PreparedOperation:
        user, obj = self._resolve_command_targets(user_id, object_id)
        if instance is not None:
            self._require_action_access(user, instance)
        elif (template := self._templates.get(obj.type.id)) is not None:
            self._require_role(user, template.create_roles)

        if not isinstance(parameter_id, str) or not parameter_id:
            raise ValueError("Команда требует идентификатор параметра")
        parameter = obj.type.parameters.get(parameter_id)
        if parameter is None:
            raise ValueError(f"Неизвестный параметр {obj.type.id}.{parameter_id}")
        if not isinstance(parameter.type, GroundType):
            raise ValueError(f"Команда обновляет только скалярные параметры: {parameter_id!r}")

        if parameter.type == DECIMAL and isinstance(value, (int, float, Decimal)) and not isinstance(value, bool):
            value = Decimal(str(value))
            if not value.is_finite():
                raise ValueError(f"Бесконечность и NaN недопустимы для {parameter_id!r}")
        new_value = GroundValue(value, ground_type=parameter.type)
        previous = obj.value.get(parameter_id)
        # A valid reading may be out of tolerance. Transition guards decide what it permits.
        updated = obj.with_values({parameter_id: new_value})
        return _PreparedOperation(
            instance,
            objects=self._objects_with_update(updated),
            parameter_change=ParameterChange(previous if isinstance(previous, GroundValue) else None, new_value),
        )

    def _objects_with_update(self, updated: CustomValue) -> dict[ObjectId, CustomValue]:
        # Conditions traverse object values, not just IDs. Refresh the immutable reference graph.
        def rewrite(value: Value) -> Value:
            if isinstance(value, CustomValue):
                return refresh(value)
            if isinstance(value, ListValue):
                items = tuple(rewrite(item) for item in value.value)
                if any(new is not old for new, old in zip(items, value.value)):
                    return ListValue(items, element_type=value.type.element_type)
            return value

        @cache
        def refresh(obj: CustomValue) -> CustomValue:
            if obj.id == updated.id:
                return updated
            changes = {}
            for name, old in obj.value.items():
                new = rewrite(old)
                if new is not old:
                    changes[name] = new
            return obj.with_values(changes) if changes else obj

        return {oid: refresh(obj) for oid, obj in self._objects.items()}

    def _receive(
        self, event: ProcessEvent, instance: ProcessInstance | None,
    ) -> _PreparedOperation:
        if instance is None:
            raise _OperationRejected("Процесс получателя ещё не запущен")
        if instance.state.is_final:
            raise _OperationRejected("Процесс получателя завершён")

        candidates = tuple(
            transition for transition in instance.template.handlers_for(instance.state.id, event.name)
            if transition.source_link and event.source in instance.obj.links.get(transition.source_link, ())
        )
        if not candidates:
            raise _OperationRejected(f"Нет обработчика события {event.name!r} от {event.source!r}")

        transition = self._select_transition(
            instance, candidates, f"событию {event.name!r}", f"Условия обработки события {event.name!r} не выполнены",
        )
        return self._apply_transition(instance, transition, instance.last_action)

    def _select_transition(
        self, instance: ProcessInstance, candidates: tuple[Transition, ...], trigger: str, unmet_reason: str,
    ) -> Transition:
        enabled = self._enabled_transitions(instance, candidates)
        selected = next(enabled, None)
        if selected is None:
            raise _OperationRejected(unmet_reason)
        if next(enabled, None) is not None:
            raise ValueError(f"Неоднозначный переход по {trigger}")

        return selected

    def _apply_transition(
        self, instance: ProcessInstance, transition: Transition, last_action: str | None,
    ) -> _PreparedOperation:
        events = self._outgoing_events(instance.obj, transition)
        return _PreparedOperation(replace(instance, state=transition.to_state, last_action=last_action), events)

    @staticmethod
    def _outgoing_events(obj: CustomValue, transition: Transition) -> tuple[ProcessEvent, ...]:
        events = []
        for rule in transition.emit:
            targets = obj.links.get(rule.to_link)
            if not targets:
                raise _OperationRejected(f"Нет получателей по связи {rule.to_link!r}")
            events.extend(ProcessEvent(rule.event, obj.id, target) for target in targets)

        return tuple(events)

    def _preview_action(
        self, instance: ProcessInstance, action_id: str, *, allowed_by_role: bool, access_error: str | None,
    ) -> ActionPreview:
        candidates = instance.template.transitions_for(instance.state.id, action_id)
        enabled: list[Transition] = []
        reason = None

        try:
            for transition in self._enabled_transitions(instance, candidates):
                enabled.append(transition)
                if len(enabled) == 2:
                    reason = f"Неоднозначный переход по действию {action_id!r}"
                    break
            if len(enabled) == 1:
                self._outgoing_events(instance.obj, enabled[0])
        except Exception as error:
            reason = str(error) or type(error).__name__

        if not candidates:
            reason = "Недоступно в текущем состоянии"
        elif not enabled and reason is None:
            reason = "Условия перехода не выполнены"

        return ActionPreview(
            action=instance.template.actions[action_id],
            allowed_by_role=allowed_by_role,
            has_transition_from_state=bool(candidates),
            condition_met=bool(enabled),
            target_states=tuple(dict.fromkeys(tr.to_state.id for tr in (enabled or candidates))),
            reason=access_error or reason,
        )

    def _enabled_transitions(
        self, instance: ProcessInstance, candidates: tuple[Transition, ...],
    ) -> Iterator[Transition]:
        return (
            transition
            for transition in candidates
            if self._evaluator.evaluate(transition.condition, instance.obj, self.instances)
        )

    def _require_action_access(self, user: User, instance: ProcessInstance) -> None:
        if instance.state.is_final:
            raise _OperationRejected("Процесс завершён")

        self._require_role(user, instance.state.roles)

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
