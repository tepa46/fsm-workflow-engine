from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from decimal import Decimal
from typing import Any

from ..objects import CustomType, CustomValue, ListType, Parameter, Value

Aggregate = Callable[[Iterable[bool]], bool]
ComparisonOperator = Callable[[Any, Any], bool]


class Expression(ABC):
    @abstractmethod
    def evaluate(self, obj: CustomValue) -> bool: ...


@dataclass(frozen=True)
class Always(Expression):
    def evaluate(self, obj: CustomValue) -> bool:
        return True


@dataclass(frozen=True, init=False)
class _ExpressionGroup(Expression):
    items: tuple[Expression, ...]

    def __init__(self, *items: Expression) -> None:
        object.__setattr__(self, "items", items)


@dataclass(frozen=True, init=False)
class And(_ExpressionGroup):
    def evaluate(self, obj: CustomValue) -> bool:
        return all(item.evaluate(obj) for item in self.items)


@dataclass(frozen=True, init=False)
class Or(_ExpressionGroup):
    def evaluate(self, obj: CustomValue) -> bool:
        return any(item.evaluate(obj) for item in self.items)


@dataclass(frozen=True)
class Not(Expression):
    inner: Expression

    def evaluate(self, obj: CustomValue) -> bool:
        return not self.inner.evaluate(obj)


@dataclass(frozen=True)
class ClassPredicate(Expression):
    target_class: CustomType

    def evaluate(self, obj: CustomValue) -> bool:
        return obj.type.is_a(self.target_class)


class ValueCheck(ABC):
    @abstractmethod
    def matches(self, value: Value, parameter: Parameter) -> bool: ...


@dataclass(frozen=True)
class Filled(ValueCheck):
    def matches(self, value: Value, parameter: Parameter) -> bool:
        return not isinstance(value.type, ListType) or bool(value.value)


@dataclass(frozen=True)
class SatisfiesConstraints(ValueCheck):
    def matches(self, value: Value, parameter: Parameter) -> bool:
        return all(constraint.check(value.value) for constraint in parameter.constraints)


@dataclass(frozen=True)
class Comparison(ValueCheck):
    operator: ComparisonOperator
    operand: object

    def __post_init__(self) -> None:
        if self.operand is None:
            raise ValueError("Оператор сравнения требует value")

    def matches(self, value: Value, parameter: Parameter) -> bool:
        return self.compare(value)

    def compare(self, value: Value) -> bool:
        right = self.operand

        match value:
            case CustomValue(id=left):
                right = right.id if isinstance(right, CustomValue) else right
            case Value(type=ListType(), value=items):
                left = len(items)
            case _:
                left = value.value

        if isinstance(left, Decimal) and isinstance(right, (str, float)):
            right = Decimal(str(right))
        if isinstance(right, Decimal) and not right.is_finite():
            raise ValueError("Ожидается конечное десятичное число")

        return self.operator(left, right)


@dataclass(frozen=True)
class ParameterPredicate(Expression):
    parameter_id: str
    check: ValueCheck

    def evaluate(self, obj: CustomValue) -> bool:
        value = obj.value.get(self.parameter_id)
        if value is None:
            return False

        return self.check.matches(value, obj.type.parameters[self.parameter_id])


@dataclass(frozen=True)
class ReferencePredicate(Expression):
    reference: str
    parameter: Expression

    def evaluate(self, obj: CustomValue) -> bool:
        target = obj.value.get(self.reference)
        if target is None:
            return False
        if not isinstance(target, CustomValue):
            raise ValueError(f"Параметр {self.reference!r} должен быть одиночной ссылкой на объект")

        return self.parameter.evaluate(target)


@dataclass(frozen=True)
class CollectionPredicate(Expression):
    collection: str
    inner: Expression
    aggregate: Aggregate

    def evaluate(self, obj: CustomValue) -> bool:
        value = obj.value.get(self.collection)
        if value is None:
            return False
        if not isinstance(value.type, ListType) or not isinstance(value.type.element_type, CustomType):
            raise ValueError(f"Параметр {self.collection!r} должен быть списком объектов")

        return self.aggregate(self.inner.evaluate(item) for item in value.value)


@dataclass(frozen=True)
class CollectionValuePredicate(Expression):
    collection: str
    comparison: Comparison
    aggregate: Aggregate

    def evaluate(self, obj: CustomValue) -> bool:
        value = obj.value.get(self.collection)
        if value is None:
            return False
        if not isinstance(value.type, ListType):
            raise ValueError(f"Параметр {self.collection!r} должен быть списком")

        return self.aggregate(self.comparison.compare(item) for item in value.value)


@dataclass(frozen=True)
class ProcessPredicate(Expression):
    link: str
    field: str
    operator: str | None
    value: object
    aggregate: str | None

    def evaluate(self, obj: CustomValue) -> bool:
        raise ValueError("Предикат связанного процесса не поддерживается в задании 3-1-1")
