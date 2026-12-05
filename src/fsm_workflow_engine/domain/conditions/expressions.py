from abc import ABC, abstractmethod
from collections.abc import Mapping
from dataclasses import dataclass
from types import MappingProxyType
from typing import TYPE_CHECKING

from ..objects import CustomValue, ObjectId

if TYPE_CHECKING:
    from ..processes import ProcessInstance


ProcessContext = Mapping[ObjectId, "ProcessInstance"]
EMPTY_CONTEXT: ProcessContext = MappingProxyType({})


class Expression(ABC):
    @abstractmethod
    def evaluate(self, obj: CustomValue, processes: ProcessContext = EMPTY_CONTEXT) -> bool: ...


@dataclass(frozen=True)
class Always(Expression):
    def evaluate(self, obj: CustomValue, processes: ProcessContext = EMPTY_CONTEXT) -> bool:
        return True


@dataclass(frozen=True, init=False)
class _ExpressionGroup(Expression):
    items: tuple[Expression, ...]

    def __init__(self, *items: Expression) -> None:
        object.__setattr__(self, "items", items)


@dataclass(frozen=True, init=False)
class And(_ExpressionGroup):
    def evaluate(self, obj: CustomValue, processes: ProcessContext = EMPTY_CONTEXT) -> bool:
        return all(item.evaluate(obj, processes) for item in self.items)


@dataclass(frozen=True, init=False)
class Or(_ExpressionGroup):
    def evaluate(self, obj: CustomValue, processes: ProcessContext = EMPTY_CONTEXT) -> bool:
        return any(item.evaluate(obj, processes) for item in self.items)


@dataclass(frozen=True)
class Not(Expression):
    inner: Expression

    def evaluate(self, obj: CustomValue, processes: ProcessContext = EMPTY_CONTEXT) -> bool:
        return not self.inner.evaluate(obj, processes)
