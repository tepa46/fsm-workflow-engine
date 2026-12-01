"""Вычисление условий по параметрам и классу объекта."""

from collections.abc import Callable, Iterable, Mapping
from decimal import Decimal
import operator

from ..models import ConditionDNF, CustomType, CustomValue, ListType, Predicate

_COMPARISONS = {
    "=": operator.eq,
    "!=": operator.ne,
    "<": operator.lt,
    "<=": operator.le,
    ">": operator.gt,
    ">=": operator.ge,
}
_EQUALITY_OPERATORS = {"=", "!="}


class ConditionEvaluator:
    def __init__(
        self,
        aggregators: Mapping[str, Callable[[Iterable[bool]], bool]] | None = None,
    ) -> None:
        self._aggregators: dict[str, Callable[[Iterable[bool]], bool]] = {
            "all": all,
            "any": any,
        }
        if aggregators is not None:
            self._aggregators.update(aggregators)

    def evaluate(self, condition: ConditionDNF, obj: CustomValue) -> bool:
        if not condition:
            return True
        return any(
            all(self._evaluate_predicate(literal.predicate, obj) != literal.negated for literal in clause)
            for clause in condition
        )

    def _evaluate_predicate(self, predicate: Predicate, obj: CustomValue) -> bool:
        if predicate.kind == "class":
            if predicate.target_class is None:
                raise ValueError(f"В предикате {predicate.id!r} не задан целевой класс")
            return obj.type.is_a(predicate.target_class)
        if predicate.kind != "param":
            raise ValueError(f"Неподдерживаемый вид предиката {predicate.kind!r}")
        if not predicate.path:
            raise ValueError(f"В предикате {predicate.id!r} не задан путь к параметру")

        head, separator, tail = predicate.path.partition(".")
        if not head or (separator and (not tail or "." in tail)):
            raise ValueError(f"Некорректный путь к параметру {predicate.path!r}")

        operation = predicate.operator
        if operation is None or (operation not in {"filled", "in_range"} and operation not in _COMPARISONS):
            raise ValueError(f"Неизвестный оператор {operation!r} в предикате {predicate.id!r}")

        aggregate = None
        if predicate.aggregate is not None:
            aggregate = self._aggregators.get(predicate.aggregate)
            if aggregate is None:
                raise ValueError(f"Неизвестный агрегатор {predicate.aggregate!r}")

        if not separator:
            if aggregate is not None:
                raise ValueError(f"Для агрегатора в пути {predicate.path!r} требуется список объектов")
            return self._evaluate_parameter(predicate, obj, head, operation)

        parameter = obj.type.parameters.get(head)
        if parameter is None:
            return False
        value = obj.value.get(head)

        if isinstance(parameter.type, CustomType):
            if aggregate is not None:
                raise ValueError(f"Для одиночной ссылки {head!r} агрегатор недопустим")
            return isinstance(value, CustomValue) and self._evaluate_parameter(predicate, value, tail, operation)

        if not isinstance(parameter.type, ListType) or not isinstance(parameter.type.element_type, CustomType):
            raise ValueError(f"Путь {predicate.path!r} должен проходить через объект или список объектов")
        if aggregate is None:
            raise ValueError(f"Для пути {predicate.path!r} требуется агрегатор")
        items = value.value if value is not None else ()
        return aggregate(self._evaluate_parameter(predicate, item, tail, operation) for item in items)

    @staticmethod
    def _evaluate_parameter(predicate: Predicate, obj: CustomValue, parameter_id: str, operation: str) -> bool:
        value = obj.value.get(parameter_id)
        if value is None:
            return False

        is_list = isinstance(value.type, ListType)
        if operation == "filled":
            return bool(value.value) if is_list else True
        if operation == "in_range":
            parameter = obj.type.parameters[parameter_id]
            return all(constraint.check(value.value) for constraint in parameter.constraints)

        compare = _COMPARISONS[operation]
        right = predicate.value
        if right is None:
            raise ValueError(f"Оператор {operation!r} в предикате {predicate.id!r} требует значение")

        if isinstance(value, CustomValue):
            if operation not in _EQUALITY_OPERATORS:
                raise ValueError(f"Для ссылки на объект недопустим оператор {operation!r}")
            right_id = right.id if isinstance(right, CustomValue) else right
            return compare(value.id, right_id)

        left = len(value.value) if is_list else value.value
        if operation not in _EQUALITY_OPERATORS and not isinstance(left, (int, Decimal)):
            raise ValueError(f"Оператор {operation!r} требует число или список")
        if isinstance(left, Decimal) and isinstance(right, (str, float)):
            right = Decimal(str(right))
        if isinstance(right, Decimal) and not right.is_finite():
            raise ValueError(f"В предикате {predicate.id!r} ожидается конечное десятичное число")
        return compare(left, right)
