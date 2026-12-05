from dataclasses import dataclass, field

from ..conditions.expressions import Always, Expression
from .action import Action
from .state import State


@dataclass(frozen=True)
class EmitRule:
    event: str
    to_link: str


@dataclass(frozen=True)
class Transition:
    from_state: State
    to_state: State
    action: Action | None = None
    condition: Expression = field(default_factory=Always)
    on_event: str | None = None
    source_link: str | None = None
    emit: tuple[EmitRule, ...] = ()

    def __post_init__(self) -> None:
        object.__setattr__(self, "emit", tuple(self.emit))
