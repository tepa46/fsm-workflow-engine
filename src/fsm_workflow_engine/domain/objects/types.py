from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from decimal import Decimal
from types import MappingProxyType

from .parameter import Parameter


@dataclass(frozen=True)
class Type(ABC):
    id: str
    title: str = field(compare=False)

    @abstractmethod
    def is_a(self, ancestor: Type) -> bool: ...


_PYTHON_TYPES = {"integer": int, "decimal": Decimal, "string": str}


class GroundType(Type):
    def is_a(self, ancestor: Type) -> bool:
        return self == ancestor

    def python_type(self) -> type:
        python_type = _PYTHON_TYPES.get(self.id)
        if python_type is None:
            raise TypeError(f"Неизвестный примитивный тип {self.id!r}")

        return python_type


INTEGER = GroundType("integer", "Целое число")
DECIMAL = GroundType("decimal", "Десятичное число")
STRING = GroundType("string", "Строка")


@dataclass(frozen=True, init=False)
class ListType(Type):
    element_type: Type

    def __init__(self, element_type: Type) -> None:
        super().__init__(f"list[{element_type.id}]", f"Список ({element_type.title})")
        object.__setattr__(self, "element_type", element_type)

    def is_a(self, ancestor: Type) -> bool:
        return isinstance(ancestor, ListType) and self.element_type.is_a(ancestor.element_type)


@dataclass(frozen=True, init=False, eq=False)
class CustomType(Type):
    """
    Пользовательский тип (класс предметной области); его объекты — CustomValue.
    declared_parameters хранит собственные объявления,
    parameters включает также унаследованные параметры с учётом переопределений.
    """

    parent: CustomType | None
    declared_parameters: Mapping[str, Parameter] = field(hash=False, repr=False)
    parameters: Mapping[str, Parameter] = field(repr=False, compare=False)

    def __init__(
        self,
        id: str,
        title: str,
        parameters: Iterable[Parameter] = (),
        *,
        parent: CustomType | None = None,
    ) -> None:
        super().__init__(id, title)
        if parent is not None and not isinstance(parent, CustomType):
            raise TypeError("Родителем может быть только пользовательский тип")

        declared: dict[str, Parameter] = {}
        effective = dict(parent.parameters) if parent is not None else {}
        for parameter in parameters:
            if parameter.id in declared:
                raise ValueError(f"Параметр {parameter.id!r} повторяется в типе {id!r}")
            inherited = effective.get(parameter.id)
            if inherited is not None and inherited.type != parameter.type:
                raise TypeError(
                    f"Нельзя изменить тип параметра {id}.{parameter.id} "
                    f"с {inherited.type.id} на {parameter.type.id}"
                )
            declared[parameter.id] = parameter
            effective[parameter.id] = parameter

        object.__setattr__(self, "parent", parent)
        object.__setattr__(self, "declared_parameters", MappingProxyType(declared))
        object.__setattr__(self, "parameters", MappingProxyType(effective))

    def is_a(self, ancestor: Type) -> bool:
        """Проверяет принадлежность к указанному типу по цепочке родителей."""
        current: CustomType | None = self
        while current is not None:
            if current == ancestor:
                return True
            current = current.parent
        return False
