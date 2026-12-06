from collections.abc import Callable, Iterable
from dataclasses import dataclass

from ..objects import STRING, CustomType, CustomValue, GroundValue, ListValue, ObjectId
from .checks import Comparison
from .expressions import EMPTY_CONTEXT, Expression, ProcessContext

Aggregate = Callable[[Iterable[bool]], bool]


@dataclass(frozen=True)
class ClassPredicate(Expression):
    target_class: CustomType

    def evaluate(self, obj: CustomValue, processes: ProcessContext = EMPTY_CONTEXT) -> bool:
        return obj.type.is_a(self.target_class)


@dataclass(frozen=True)
class FilledPredicate(Expression):
    parameter_id: str

    def evaluate(self, obj: CustomValue, processes: ProcessContext = EMPTY_CONTEXT) -> bool:
        value = obj.value.get(self.parameter_id)
        if value is None:
            return False

        return not isinstance(value, ListValue) or bool(value.value)


@dataclass(frozen=True)
class SatisfiesConstraints(Expression):
    parameter_id: str

    def evaluate(self, obj: CustomValue, processes: ProcessContext = EMPTY_CONTEXT) -> bool:
        value = obj.value.get(self.parameter_id)
        if value is None:
            return False

        parameter = obj.type.parameters[self.parameter_id]
        return all(constraint.check(value.value) for constraint in parameter.constraints)


@dataclass(frozen=True)
class ComparisonPredicate(Expression):
    parameter_id: str
    comparison: Comparison

    def evaluate(self, obj: CustomValue, processes: ProcessContext = EMPTY_CONTEXT) -> bool:
        value = obj.value.get(self.parameter_id)
        if value is None:
            return False

        return self.comparison.matches(value)


@dataclass(frozen=True)
class ReferencePredicate(Expression):
    reference: str
    parameter: Expression

    def evaluate(self, obj: CustomValue, processes: ProcessContext = EMPTY_CONTEXT) -> bool:
        target = obj.value.get(self.reference)
        if target is None:
            return False
        if not isinstance(target, CustomValue):
            raise ValueError(f"Параметр {self.reference!r} должен быть одиночной ссылкой на объект")

        return self.parameter.evaluate(target, processes)


@dataclass(frozen=True)
class CollectionPredicate(Expression):
    collection: str
    inner: Expression
    aggregate: Aggregate

    def evaluate(self, obj: CustomValue, processes: ProcessContext = EMPTY_CONTEXT) -> bool:
        value = obj.value.get(self.collection)
        if value is None:
            return False
        if not isinstance(value, ListValue) or not isinstance(value.type.element_type, CustomType):
            raise ValueError(f"Параметр {self.collection!r} должен быть списком объектов")

        return self.aggregate(self.inner.evaluate(item, processes) for item in value.value)


@dataclass(frozen=True)
class CollectionValuePredicate(Expression):
    collection: str
    comparison: Comparison
    aggregate: Aggregate

    def evaluate(self, obj: CustomValue, processes: ProcessContext = EMPTY_CONTEXT) -> bool:
        value = obj.value.get(self.collection)
        if value is None:
            return False
        if not isinstance(value, ListValue):
            raise ValueError(f"Параметр {self.collection!r} должен быть списком")

        return self.aggregate(self.comparison.matches(item) for item in value.value)


@dataclass(frozen=True)
class ProcessPredicate(Expression):
    link: str
    field: str
    comparison: Comparison
    aggregate: Aggregate

    def evaluate(self, obj: CustomValue, processes: ProcessContext = EMPTY_CONTEXT) -> bool:
        targets = obj.links.get(self.link, ())
        if not targets:
            return False

        def matches(target: ObjectId) -> bool:
            instance = processes.get(target)
            if instance is None:
                return False
            actual = instance.state.id if self.field == "state" else instance.last_action
            return actual is not None and self.comparison.matches(GroundValue(actual, ground_type=STRING))

        return self.aggregate(matches(target) for target in targets)
