from abc import ABC, abstractmethod
from collections.abc import Callable
from dataclasses import dataclass
from decimal import Decimal
from typing import Any

from ..objects import CustomValue, ListType, Parameter, Value

ComparisonOperator = Callable[[Any, Any], bool]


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
