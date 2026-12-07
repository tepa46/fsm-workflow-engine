from collections.abc import Callable
from dataclasses import dataclass

from ..objects import Value

ComparisonOperator = Callable[[Value, Value], bool]


@dataclass(frozen=True)
class Comparison:
    operator: ComparisonOperator
    operand: Value

    def __post_init__(self) -> None:
        if not isinstance(self.operand, Value):
            raise TypeError("Операнд сравнения должен быть экземпляром Value")

    def matches(self, value: Value) -> bool:
        return self.operator(value, self.operand)
