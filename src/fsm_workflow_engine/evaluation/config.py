import operator
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from decimal import Decimal
from types import MappingProxyType
from typing import Any

from ..domain.conditions import Aggregate, ComparisonOperator
from ..domain.objects import CustomValue, ListValue, Value


def _builtin_comparison(
    compare: Callable[[Any, Any], bool], *, ordered_name: str | None = None
) -> ComparisonOperator:
    def compare_values(value: Value, operand: Value) -> bool:
        right = operand.id if isinstance(operand, CustomValue) else operand.value

        match value:
            case CustomValue():
                left = value.id
            case ListValue():
                left = len(value.value)
            case _:
                left = value.value

        if isinstance(left, Decimal) and isinstance(right, str):
            right = Decimal(right)
        if isinstance(right, Decimal) and not right.is_finite():
            raise ValueError("Ожидается конечное десятичное число")
        if ordered_name is not None and not isinstance(left, (int, Decimal)):
            raise ValueError(f"Оператор {ordered_name!r} требует число или список")

        return compare(left, right)

    return compare_values


_DEFAULT_AGGREGATORS = {"all": all, "any": any}
_DEFAULT_OPERATORS = {
    "=": _builtin_comparison(operator.eq),
    "!=": _builtin_comparison(operator.ne),
    "<": _builtin_comparison(operator.lt, ordered_name="<"),
    "<=": _builtin_comparison(operator.le, ordered_name="<="),
    ">": _builtin_comparison(operator.gt, ordered_name=">"),
    ">=": _builtin_comparison(operator.ge, ordered_name=">="),
}


@dataclass(frozen=True)
class ConditionConfig:
    aggregators: Mapping[str, Aggregate] = field(default_factory=dict)
    operators: Mapping[str, ComparisonOperator] = field(default_factory=dict)

    def __post_init__(self) -> None:
        object.__setattr__(self, "aggregators", MappingProxyType({**_DEFAULT_AGGREGATORS, **self.aggregators}))
        object.__setattr__(self, "operators", MappingProxyType({**_DEFAULT_OPERATORS, **self.operators}))


DEFAULT_CONDITION_CONFIG = ConditionConfig()
