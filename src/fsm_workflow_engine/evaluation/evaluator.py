from collections.abc import Mapping

from ..domain.conditions import Aggregate, ComparisonOperator, Expression
from ..domain.conditions.expressions import EMPTY_CONTEXT, ProcessContext
from ..domain.objects import CustomValue
from .config import ConditionConfig


class ConditionEvaluator:
    def __init__(
        self,
        *,
        aggregators: Mapping[str, Aggregate] | None = None,
        operators: Mapping[str, ComparisonOperator] | None = None,
    ) -> None:
        self.config = ConditionConfig(aggregators=aggregators or {}, operators=operators or {})

    def evaluate(self, condition: Expression, obj: CustomValue, processes: ProcessContext = EMPTY_CONTEXT) -> bool:
        return condition.evaluate(obj, processes)
