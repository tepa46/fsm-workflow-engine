import operator
from collections.abc import Mapping
from dataclasses import dataclass, field
from decimal import Decimal
from types import MappingProxyType
from typing import Any

from ..domain.conditions import Aggregate, ComparisonOperator


def _ordered_comparison(name: str, compare: ComparisonOperator) -> ComparisonOperator:
    def compare_numbers(left: Any, right: Any) -> bool:
        if not isinstance(left, (int, Decimal)):
            raise ValueError(f"Оператор {name!r} требует число или список")
        return compare(left, right)

    return compare_numbers


_DEFAULT_AGGREGATORS = {"all": all, "any": any}
_DEFAULT_OPERATORS = {
    "=": operator.eq,
    "!=": operator.ne,
    "<": _ordered_comparison("<", operator.lt),
    "<=": _ordered_comparison("<=", operator.le),
    ">": _ordered_comparison(">", operator.gt),
    ">=": _ordered_comparison(">=", operator.ge),
}


@dataclass(frozen=True)
class ConditionConfig:
    aggregators: Mapping[str, Aggregate] = field(default_factory=dict)
    operators: Mapping[str, ComparisonOperator] = field(default_factory=dict)

    def __post_init__(self) -> None:
        object.__setattr__(self, "aggregators", MappingProxyType({**_DEFAULT_AGGREGATORS, **self.aggregators}))
        object.__setattr__(self, "operators", MappingProxyType({**_DEFAULT_OPERATORS, **self.operators}))


DEFAULT_CONDITION_CONFIG = ConditionConfig()
