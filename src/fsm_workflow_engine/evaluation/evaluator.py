from collections.abc import Mapping

from ..objects import CustomValue
from .config import ConditionConfig
from .expressions import Aggregate, ComparisonOperator, Expression


class ConditionEvaluator:
    def __init__(
        self,
        *,
        aggregators: Mapping[str, Aggregate] | None = None,
        operators: Mapping[str, ComparisonOperator] | None = None,
    ) -> None:
        self.config = ConditionConfig(aggregators=aggregators or {}, operators=operators or {})

    def evaluate(self, condition: Expression, obj: CustomValue) -> bool:
        return condition.evaluate(obj)
