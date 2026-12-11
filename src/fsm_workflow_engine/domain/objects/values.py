from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import NewType

from .types import CustomType, GroundType, ListType, Type

ObjectId = NewType("ObjectId", str)


class Value(ABC):
    type: Type
    value: object

    @abstractmethod
    def validate_payload(self, raw: object) -> None: ...


@dataclass(frozen=True, init=False)
class GroundValue(Value):
    type: GroundType = field(init=False)
    value: object

    def __init__(self, value: object, *, ground_type: GroundType) -> None:
        if not isinstance(ground_type, GroundType):
            raise TypeError("Для GroundValue требуется GroundType")

        object.__setattr__(self, "type", ground_type)
        self.validate_payload(value)
        object.__setattr__(self, "value", value)

    def validate_payload(self, raw: object) -> None:
        raw_type = self.type.raw_type()
        if not isinstance(raw, raw_type) or isinstance(raw, bool):
            raise TypeError(f"Ожидалось {raw_type.__name__} для {self.type.id}, получено {type(raw).__name__}")


@dataclass(frozen=True, init=False)
class ListValue(Value):
    type: ListType = field(init=False)
    value: tuple[Value, ...]

    def __init__(self, value: tuple[Value, ...], *, element_type: Type) -> None:
        if not isinstance(element_type, Type):
            raise TypeError("element_type должен быть типом элемента списка")

        object.__setattr__(self, "type", ListType(element_type))
        self.validate_payload(value)
        object.__setattr__(self, "value", value)

    def validate_payload(self, raw: object) -> None:
        if not isinstance(raw, tuple):
            raise TypeError(f"Ожидался tuple для {self.type.id}, получено {type(raw).__name__}")

        element_type = self.type.element_type
        for item in raw:
            if not isinstance(item, Value) or not item.type.is_a(element_type):
                raise TypeError(f"Элемент {item!r} несовместим с типом {element_type.id}")


@dataclass(frozen=True, eq=False, init=False)
class CustomValue(Value):
    """Экземпляр CustomType с идентификатором, значениями и связями."""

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
        if not isinstance(type, CustomType):
            raise TypeError("Для CustomValue требуется CustomType")

        object.__setattr__(self, "type", type)

        provided_values = {} if values is None else values
        self.validate_payload(provided_values)
        resolved_values = self._resolve_values(provided_values)
        frozen_links = MappingProxyType(
            {name: tuple(targets) for name, targets in (links or {}).items()}
        )

        object.__setattr__(self, "id", id)
        object.__setattr__(self, "value", MappingProxyType(resolved_values))
        object.__setattr__(self, "links", frozen_links)

    def with_values(self, updates: Mapping[str, Value]) -> CustomValue:
        # A missing value may have explicitly overridden a schema default with null.
        values: dict[str, Value | None] = dict.fromkeys(self.type.parameters)
        values.update(self.value)
        values.update(updates)
        return CustomValue(self.id, self.type, values=values, links=self.links)

    def validate_payload(self, raw: object) -> None:
        if not isinstance(raw, Mapping):
            raise TypeError(f"Ожидалось отображение параметров для {self.type.id!r}")

        for parameter_id, value in raw.items():
            parameter = self.type.parameters.get(parameter_id)
            if parameter is None:
                raise KeyError(f"Неизвестный параметр {self.type.id}.{parameter_id}")
            if value is None:
                continue
            if not isinstance(value, Value):
                raise TypeError(f"Параметр {self.type.id}.{parameter_id} должен содержать Value")

            parameter.validate_value_type(value)

    def _resolve_values(self, provided_values: Mapping[str, Value | None]) -> dict[str, Value]:
        resolved_values: dict[str, Value] = {}
        for parameter_id, parameter in self.type.parameters.items():
            value = provided_values.get(parameter_id, parameter.default)

            if value is not None:
                resolved_values[parameter_id] = value
            elif isinstance(parameter.type, ListType):
                resolved_values[parameter_id] = ListValue((), element_type=parameter.type.element_type)

        return resolved_values
