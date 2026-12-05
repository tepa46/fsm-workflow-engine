from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from decimal import Decimal
from typing import Any

from .types import DECIMAL, INTEGER, ListType, Type

class Constraint(ABC):
    """Ограничение на значение параметра."""

    @abstractmethod
    def supports(self, param_type: Type) -> bool: ...

    @abstractmethod
    def check(self, value: Any) -> bool: ...


@dataclass(frozen=True)
class Min(Constraint):
    """Включительная нижняя граница целого или десятичного числа."""

    minimum: int | Decimal

    def __post_init__(self) -> None:
        if isinstance(self.minimum, bool) or not isinstance(self.minimum, (int, Decimal)):
            raise TypeError("Граница Min должна быть int или Decimal")
        if isinstance(self.minimum, Decimal) and not self.minimum.is_finite():
            raise ValueError("Граница Min должна быть конечным числом")

    def supports(self, param_type: Type) -> bool:
        return param_type in (INTEGER, DECIMAL)

    def check(self, value: int | Decimal) -> bool:
        return value >= self.minimum


@dataclass(frozen=True)
class Max(Constraint):
    """Включительная верхняя граница целого или десятичного числа."""

    maximum: int | Decimal

    def __post_init__(self) -> None:
        if isinstance(self.maximum, bool) or not isinstance(self.maximum, (int, Decimal)):
            raise TypeError("Граница Max должна быть int или Decimal")
        if isinstance(self.maximum, Decimal) and not self.maximum.is_finite():
            raise ValueError("Граница Max должна быть конечным числом")

    def supports(self, param_type: Type) -> bool:
        return param_type in (INTEGER, DECIMAL)

    def check(self, value: int | Decimal) -> bool:
        return value <= self.maximum


@dataclass(frozen=True)
class MinQuantity(Constraint):
    """Включительная нижняя граница количества элементов состава."""

    minimum: int

    def __post_init__(self) -> None:
        if isinstance(self.minimum, bool) or not isinstance(self.minimum, int) or self.minimum < 0:
            raise ValueError("MinQuantity должно быть неотрицательным целым числом")

    def supports(self, param_type: Type) -> bool:
        return isinstance(param_type, ListType)

    def check(self, value: tuple[object, ...]) -> bool:
        return len(value) >= self.minimum


@dataclass(frozen=True)
class MaxQuantity(Constraint):
    """Включительная верхняя граница количества элементов состава."""

    maximum: int

    def __post_init__(self) -> None:
        if isinstance(self.maximum, bool) or not isinstance(self.maximum, int) or self.maximum < 0:
            raise ValueError("MaxQuantity должно быть неотрицательным целым числом")

    def supports(self, param_type: Type) -> bool:
        return isinstance(param_type, ListType)

    def check(self, value: tuple[object, ...]) -> bool:
        return len(value) <= self.maximum
