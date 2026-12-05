from dataclasses import dataclass, field


@dataclass(frozen=True)
class Role:
    id: str
    title: str


@dataclass(frozen=True)
class User:
    id: str
    name: str
    roles: frozenset[str] = field(default_factory=frozenset)

    def __post_init__(self) -> None:
        object.__setattr__(self, "roles", frozenset(self.roles))
