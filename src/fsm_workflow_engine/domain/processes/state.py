from dataclasses import dataclass, field


@dataclass(frozen=True)
class State:
    id: str
    title: str
    is_initial: bool = False
    is_final: bool = False
    roles: frozenset[str] = field(default_factory=frozenset)

    def __post_init__(self) -> None:
        object.__setattr__(self, "roles", frozenset(self.roles))
