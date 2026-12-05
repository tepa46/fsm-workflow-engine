from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Any, NewType

from .types import CustomType, ListType, Type

ObjectId = NewType("ObjectId", str)


@dataclass(frozen=True)
class Value:
    type: Type
    value: Any

    def __post_init__(self) -> None:
        self.type.validate_payload(self.value)


@dataclass(frozen=True, eq=False, init=False)
class CustomValue(Value):
    """
    Объект предметной области: экземпляр CustomType с id, значениями и связями.
    Сравнение и хэширование идут по паре (id, type.id).
    """

    id: ObjectId
    type: CustomType
    value: Mapping[str, Value] = field(repr=False)
    links: Mapping[str, tuple[ObjectId, ...]] = field(repr=False)

    def __init__(
        self,
        id: ObjectId,
        type: CustomType,
        values: Mapping[str, Value | None] | None = None,
        links: Mapping[str, Iterable[ObjectId]] | None = None,
    ) -> None:
        resolved_values = self._resolve_values(type, values or {})
        frozen_links = MappingProxyType(
            {name: tuple(targets) for name, targets in (links or {}).items()}
        )

        object.__setattr__(self, "id", id)
        object.__setattr__(self, "type", type)
        object.__setattr__(self, "value", MappingProxyType(resolved_values))
        object.__setattr__(self, "links", frozen_links)

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, CustomValue):
            return NotImplemented
        return (self.id, self.type.id) == (other.id, other.type.id)

    def __hash__(self) -> int:
        return hash((self.id, self.type.id))

    @staticmethod
    def _resolve_values(
        object_type: CustomType, provided_values: Mapping[str, Value | None]
    ) -> dict[str, Value]:
        for parameter_id in provided_values:
            if parameter_id not in object_type.parameters:
                raise KeyError(f"Неизвестный параметр {object_type.id}.{parameter_id}")

        resolved_values: dict[str, Value] = {}
        for parameter_id, parameter in object_type.parameters.items():
            value = provided_values.get(parameter_id)
            if value is not None:
                parameter.validate_value_type(value)
            elif parameter_id not in provided_values:
                value = parameter.default

            if value is not None:
                resolved_values[parameter_id] = value
            elif isinstance(parameter.type, ListType):
                resolved_values[parameter_id] = Value(parameter.type, ())

        return resolved_values
