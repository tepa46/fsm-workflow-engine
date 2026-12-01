from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from decimal import Decimal
from types import MappingProxyType
from typing import Any, Generic, NewType, TypeVar

ObjectId = NewType("ObjectId", str)

T = TypeVar("T")
V = TypeVar("V")
V_contra = TypeVar("V_contra", contravariant=True)
E = TypeVar("E")


# --- 1. Типы (Type Object) ---


@dataclass(frozen=True, eq=False)
class Type(Generic[T]):
    id: str
    title: str

    def __eq__(self, other: object) -> bool:
        if type(self) is not type(other):
            return NotImplemented
        return self.id == other.id

    def __hash__(self) -> int:
        return hash((type(self), self.id))


class GroundType(Type[T]):
    """Встроенный тип системы."""


INTEGER: Type[int] = GroundType("integer", "Целое число")
DECIMAL: Type[Decimal] = GroundType("decimal", "Десятичное число")
STRING: Type[str] = GroundType("string", "Строка")


@dataclass(frozen=True, init=False)
class ListType(GroundType[tuple["Value[E]", ...]], Generic[E]):
    """Состав: список значений элементов указанного типа."""

    element_type: Type[E]

    def __init__(self, element_type: Type[E]) -> None:
        super().__init__(f"list[{element_type.id}]", f"Список ({element_type.title})")
        object.__setattr__(self, "element_type", element_type)


# --- 2. Значения ---


@dataclass(frozen=True)
class Value(Generic[T]):
    """Значение параметра: тип + payload этого типа."""

    type: Type[T]
    value: T

    def __post_init__(self) -> None:
        _validate_runtime_value(self.type, self.value)


@dataclass(frozen=True, eq=False, init=False)
class CustomValue(Value[Mapping[str, Value[Any]]]):
    """
    Объект предметной области: экземпляр CustomType с id, значениями и связями.
    Сравнение и хэширование идут по паре (id, type.id).
    """

    id: ObjectId
    type: CustomType
    value: Mapping[str, Value[Any]] = field(repr=False)
    links: Mapping[str, tuple[ObjectId, ...]] = field(repr=False)

    def __init__(
        self,
        id: ObjectId,
        type: CustomType,
        values: Mapping[str, Value[Any] | None] | None = None,
        links: Mapping[str, Iterable[ObjectId]] | None = None,
    ) -> None:
        supplied = dict(values) if values is not None else {}
        parameters = type.parameters
        for key in supplied:
            if key not in parameters:
                raise KeyError(f"Неизвестный параметр {type.id}.{key}")

        bound: dict[str, Value[Any]] = {}
        for key, parameter in parameters.items():
            match parameter.type:
                case ListType():
                    if key in supplied:
                        value = supplied[key]
                        if value is None:
                            bound[key] = Value(parameter.type, ())
                        else:
                            if not _value_compatible(value, parameter.type):
                                raise _mismatch_error(value, parameter)
                            bound[key] = value
                    elif parameter.default is not None:
                        bound[key] = parameter.default
                    else:
                        bound[key] = Value(parameter.type, ())
                case _:
                    value = supplied.get(key)
                    if value is not None:
                        if not _value_compatible(value, parameter.type):
                            raise _mismatch_error(value, parameter)
                        bound[key] = value
                    elif key not in supplied and parameter.default is not None:
                        bound[key] = parameter.default

        frozen_links = MappingProxyType(
            {name: tuple(targets) for name, targets in (links or {}).items()}
        )

        object.__setattr__(self, "id", id)
        object.__setattr__(self, "type", type)
        object.__setattr__(self, "value", MappingProxyType(bound))
        object.__setattr__(self, "links", frozen_links)

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, CustomValue):
            return NotImplemented
        return (self.id, self.type.id) == (other.id, other.type.id)

    def __hash__(self) -> int:
        return hash((self.id, self.type.id))


# --- 3. Ограничения ---


class Constraint(ABC, Generic[V_contra]):
    """Ограничение на значение параметра, контравариантное по типу значения."""

    @abstractmethod
    def supports(self, param_type: Type[Any]) -> bool: ...

    @abstractmethod
    def check(self, value: V_contra) -> bool: ...


@dataclass(frozen=True)
class Min(Constraint[int | Decimal]):
    """Включительная нижняя граница целого или десятичного числа."""

    minimum: int | Decimal

    def __post_init__(self) -> None:
        if isinstance(self.minimum, bool) or not isinstance(self.minimum, (int, Decimal)):
            raise TypeError("Граница Min должна быть int или Decimal")
        if isinstance(self.minimum, Decimal) and not self.minimum.is_finite():
            raise ValueError("Граница Min должна быть конечным числом")

    def supports(self, param_type: Type[Any]) -> bool:
        return param_type in (INTEGER, DECIMAL)

    def check(self, value: int | Decimal) -> bool:
        return value >= self.minimum


@dataclass(frozen=True)
class Max(Constraint[int | Decimal]):
    """Включительная верхняя граница целого или десятичного числа."""

    maximum: int | Decimal

    def __post_init__(self) -> None:
        if isinstance(self.maximum, bool) or not isinstance(self.maximum, (int, Decimal)):
            raise TypeError("Граница Max должна быть int или Decimal")
        if isinstance(self.maximum, Decimal) and not self.maximum.is_finite():
            raise ValueError("Граница Max должна быть конечным числом")

    def supports(self, param_type: Type[Any]) -> bool:
        return param_type in (INTEGER, DECIMAL)

    def check(self, value: int | Decimal) -> bool:
        return value <= self.maximum


@dataclass(frozen=True)
class MinQuantity(Constraint[tuple[object, ...]]):
    """Включительная нижняя граница количества элементов состава."""

    minimum: int

    def __post_init__(self) -> None:
        if isinstance(self.minimum, bool) or not isinstance(self.minimum, int) or self.minimum < 0:
            raise ValueError("MinQuantity должно быть неотрицательным целым числом")

    def supports(self, param_type: Type[Any]) -> bool:
        return isinstance(param_type, ListType)

    def check(self, value: tuple[object, ...]) -> bool:
        return len(value) >= self.minimum


@dataclass(frozen=True)
class MaxQuantity(Constraint[tuple[object, ...]]):
    """Включительная верхняя граница количества элементов состава."""

    maximum: int

    def __post_init__(self) -> None:
        if isinstance(self.maximum, bool) or not isinstance(self.maximum, int) or self.maximum < 0:
            raise ValueError("MaxQuantity должно быть неотрицательным целым числом")

    def supports(self, param_type: Type[Any]) -> bool:
        return isinstance(param_type, ListType)

    def check(self, value: tuple[object, ...]) -> bool:
        return len(value) <= self.maximum


# --- 4. Параметры и пользовательские классы ---


@dataclass(frozen=True)
class Parameter(Generic[V]):
    id: str
    title: str
    type: Type[V]
    default: Value[V] | None = None
    constraints: tuple[Constraint[V], ...] = ()

    def __post_init__(self) -> None:
        frozen_constraints = tuple(self.constraints)
        min_num: int | Decimal | None = None
        max_num: int | Decimal | None = None
        min_qty: int | None = None
        max_qty: int | None = None

        for constraint in frozen_constraints:
            if not constraint.supports(self.type):
                raise TypeError(
                    f"Ограничение {type(constraint).__name__} не применимо "
                    f"к типу {self.type.id} параметра {self.id!r}"
                )
            if isinstance(constraint, Min):
                min_num = constraint.minimum if min_num is None else max(min_num, constraint.minimum)
            elif isinstance(constraint, Max):
                max_num = constraint.maximum if max_num is None else min(max_num, constraint.maximum)
            elif isinstance(constraint, MinQuantity):
                min_qty = constraint.minimum if min_qty is None else max(min_qty, constraint.minimum)
            elif isinstance(constraint, MaxQuantity):
                max_qty = constraint.maximum if max_qty is None else min(max_qty, constraint.maximum)

        if min_num is not None and max_num is not None and min_num > max_num:
            raise ValueError(
                f"Нижняя граница ({min_num}) больше верхней ({max_num}) у параметра {self.id!r}"
            )
        if min_qty is not None and max_qty is not None and min_qty > max_qty:
            raise ValueError(
                f"Минимальное количество ({min_qty}) больше максимального ({max_qty}) у параметра {self.id!r}"
            )

        if self.default is not None and not _value_compatible(self.default, self.type):
            raise _mismatch_error(self.default, self)

        object.__setattr__(self, "constraints", frozen_constraints)


@dataclass(frozen=True, init=False, eq=False)
class CustomType(Type[Mapping[str, Value[Any]]]):
    """
    Пользовательский тип (класс предметной области); его объекты — CustomValue.
    declared_parameters хранит собственные объявления,
    parameters включает также унаследованные параметры с учётом переопределений.
    """

    parent: CustomType | None
    declared_parameters: Mapping[str, Parameter[Any]] = field(hash=False, repr=False)
    parameters: Mapping[str, Parameter[Any]] = field(repr=False, compare=False)

    def __init__(
        self,
        id: str,
        title: str,
        parameters: Iterable[Parameter[Any]] = (),
        *,
        parent: CustomType | None = None,
    ) -> None:
        super().__init__(id, title)
        if parent is not None and not isinstance(parent, CustomType):
            raise TypeError("Родителем может быть только пользовательский тип")

        declared: dict[str, Parameter[Any]] = {}
        effective = dict(parent.parameters) if parent is not None else {}
        for parameter in parameters:
            if parameter.id in declared:
                raise ValueError(f"Параметр {parameter.id!r} повторяется в типе {id!r}")
            inherited = effective.get(parameter.id)
            if inherited is not None and inherited.type != parameter.type:
                raise TypeError(
                    f"Нельзя изменить тип параметра {id}.{parameter.id} "
                    f"с {inherited.type.id} на {parameter.type.id}"
                )
            declared[parameter.id] = parameter
            effective[parameter.id] = parameter

        object.__setattr__(self, "parent", parent)
        object.__setattr__(self, "declared_parameters", MappingProxyType(declared))
        object.__setattr__(self, "parameters", MappingProxyType(effective))

    def is_a(self, ancestor: CustomType) -> bool:
        """Проверяет принадлежность к указанному типу по цепочке родителей."""
        current: CustomType | None = self
        while current is not None:
            if current.id == ancestor.id:
                return True
            current = current.parent
        return False


# --- 5. Пользователи, процессы, сервис и лог ---


@dataclass(frozen=True)
class Role:
    id: str
    title: str


@dataclass(frozen=True)
class User:
    id: str
    name: str
    roles: frozenset[str] = field(default_factory=frozenset)

    def __post_init__(self) -> None:
        object.__setattr__(self, "roles", frozenset(self.roles))


@dataclass(frozen=True)
class Predicate:
    id: str
    kind: str                          # "param" | "class" | "process"
    path: str | None = None
    operator: str | None = None        # "filled" | "=" | "!=" | "<" | "<=" | ">" | ">=" | "in_range"
    value: Any = None
    aggregate: str | None = None       # "all" | "any" | None
    target_class: CustomType | None = None
    link: str | None = None
    field: str | None = None


@dataclass(frozen=True)
class Literal:
    predicate: Predicate
    negated: bool = False


ConditionDNF = tuple[tuple[Literal, ...], ...]


@dataclass(frozen=True)
class Action:
    id: str
    title: str


@dataclass(frozen=True)
class State:
    id: str
    title: str
    is_initial: bool = False
    is_final: bool = False
    roles: frozenset[str] = field(default_factory=frozenset)

    def __post_init__(self) -> None:
        object.__setattr__(self, "roles", frozenset(self.roles))


@dataclass(frozen=True)
class EmitRule:
    event: str
    to_link: str


@dataclass(frozen=True)
class Transition:
    from_state: State
    to_state: State
    action: Action | None = None
    condition: ConditionDNF = ()
    on_event: str | None = None
    source_link: str | None = None
    emit: tuple[EmitRule, ...] = ()

    def __post_init__(self) -> None:
        frozen_dnf = tuple(tuple(clause) for clause in self.condition)
        object.__setattr__(self, "condition", frozen_dnf)
        object.__setattr__(self, "emit", tuple(self.emit))


@dataclass(frozen=True)
class ProcessTemplate:
    id: str
    title: str
    target_class: CustomType
    initial_state: State
    create_roles: frozenset[str] = field(default_factory=frozenset)
    actions: Mapping[str, Action] = field(default_factory=dict)
    predicates: Mapping[str, Predicate] = field(default_factory=dict)
    states: Mapping[str, State] = field(default_factory=dict)
    transitions: tuple[Transition, ...] = ()

    def __post_init__(self) -> None:
        object.__setattr__(self, "create_roles", frozenset(self.create_roles))
        object.__setattr__(self, "actions", MappingProxyType(dict(self.actions)))
        object.__setattr__(self, "predicates", MappingProxyType(dict(self.predicates)))
        object.__setattr__(self, "states", MappingProxyType(dict(self.states)))
        object.__setattr__(self, "transitions", tuple(self.transitions))


@dataclass
class ProcessInstance:
    obj: CustomValue
    template: ProcessTemplate
    state: State
    last_action: str | None = None


@dataclass(frozen=True)
class ServiceMessage:
    event: str
    payload: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        object.__setattr__(self, "payload", MappingProxyType(dict(self.payload)))


@dataclass(frozen=True)
class Command:
    type: str                          # "start" | "action"
    user_id: str
    object_id: ObjectId
    action_id: str | None = None


@dataclass(frozen=True)
class LogEntry:
    id: str
    entry_type: str                    # "command" | "event" | "service"
    result: str                        # "accepted" | "rejected" | "error"
    command: Mapping[str, Any] | None = None
    user: str | None = None
    object_id: str | None = None
    state_before: str | None = None
    state_after: str | None = None
    reason: str | None = None
    caused_by: str | None = None
    source_object: str | None = None
    event_name: str | None = None

    def __post_init__(self) -> None:
        if self.command is not None:
            object.__setattr__(self, "command", MappingProxyType(dict(self.command)))


# --- Внутренние проверки совместимости ---


def _mismatch_error(value: Value[Any], parameter: Parameter[Any]) -> TypeError:
    return TypeError(
        f"Значение типа {value.type.id} несовместимо "
        f"с типом параметра {parameter.id} ({parameter.type.id})"
    )


def _type_compatible(actual: Type[Any], expected: Type[Any]) -> bool:
    if isinstance(actual, CustomType) and isinstance(expected, CustomType):
        return actual.is_a(expected)
    if isinstance(actual, ListType) and isinstance(expected, ListType):
        return _type_compatible(actual.element_type, expected.element_type)
    return actual == expected


def _value_compatible(value: Value[Any], expected_type: Type[Any]) -> bool:
    if isinstance(expected_type, CustomType):
        return isinstance(value, CustomValue) and value.type.is_a(expected_type)
    if isinstance(expected_type, ListType):
        if not isinstance(value.type, ListType) or not isinstance(value.value, tuple):
            return False
        if not _type_compatible(value.type.element_type, expected_type.element_type):
            return False
        return all(_value_compatible(item, expected_type.element_type) for item in value.value)
    return value.type == expected_type


def _validate_runtime_value(val_type: Type[Any], raw: Any) -> None:
    if val_type is INTEGER:
        if isinstance(raw, bool) or not isinstance(raw, int):
            raise TypeError(f"Ожидалось int для {val_type.id}, получено {type(raw).__name__}")
    elif val_type is DECIMAL:
        if not isinstance(raw, Decimal):
            raise TypeError(f"Ожидалось Decimal для {val_type.id}, получено {type(raw).__name__}")
        if not raw.is_finite():
            raise ValueError("Бесконечность и NaN недопустимы для DECIMAL")
    elif val_type is STRING:
        if not isinstance(raw, str):
            raise TypeError(f"Ожидалось str для {val_type.id}, получено {type(raw).__name__}")
    elif isinstance(val_type, ListType):
        if not isinstance(raw, tuple):
            raise TypeError(f"Ожидался tuple для {val_type.id}, получено {type(raw).__name__}")
        for item in raw:
            if not isinstance(item, Value) or not _value_compatible(item, val_type.element_type):
                raise TypeError(f"Элемент {item!r} несовместим с типом {val_type.element_type.id}")
    elif isinstance(val_type, CustomType):
        raise TypeError("Для пользовательского типа создавайте CustomValue")