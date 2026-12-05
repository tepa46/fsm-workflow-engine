from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .constraints import Constraint
    from .types import Type
    from .values import Value


@dataclass(frozen=True)
class Parameter:
    id: str
    title: str
    type: Type
    default: Value | None = None
    constraints: tuple[Constraint, ...] = ()

    def __post_init__(self) -> None:
        frozen_constraints = tuple(self.constraints)
        for constraint in frozen_constraints:
            if not constraint.supports(self.type):
                raise TypeError(
                    f"Ограничение {type(constraint).__name__} не применимо "
                    f"к типу {self.type.id} параметра {self.id!r}"
                )

        if self.default is not None:
            self.validate_value_type(self.default)

        object.__setattr__(self, "constraints", frozen_constraints)

    def validate_value_type(self, value: Value) -> None:
        if not value.type.is_a(self.type):
            raise TypeError(
                f"Значение типа {value.type.id} несовместимо "
                f"с типом параметра {self.id} ({self.type.id})"
            )
