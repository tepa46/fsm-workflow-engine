"""Пользователи, шаблоны и экземпляры процессов."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from types import MappingProxyType

from ..evaluation import Always, Expression
from ..objects import CustomType, CustomValue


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


@dataclass(frozen=True)
class Action:
    id: str
    title: str


@dataclass(frozen=True)
class State:
    id: str
    title: str
    is_initial: bool = False
    is_final: bool = False
    roles: frozenset[str] = field(default_factory=frozenset)

    def __post_init__(self) -> None:
        object.__setattr__(self, "roles", frozenset(self.roles))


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


@dataclass(frozen=True)
class ProcessTemplate:
    id: str
    title: str
    target_class: CustomType
    initial_state: State
    create_roles: frozenset[str] = field(default_factory=frozenset)
    actions: Mapping[str, Action] = field(default_factory=dict)
    predicates: Mapping[str, Expression] = field(default_factory=dict)
    states: Mapping[str, State] = field(default_factory=dict)
    transitions: tuple[Transition, ...] = ()
    _transition_index: Mapping[tuple[str, str], tuple[Transition, ...]] = field(
        init=False, repr=False, compare=False,
    )

    def __post_init__(self) -> None:
        transitions = tuple(self.transitions)

        object.__setattr__(self, "create_roles", frozenset(self.create_roles))
        object.__setattr__(self, "actions", MappingProxyType(dict(self.actions)))
        object.__setattr__(self, "predicates", MappingProxyType(dict(self.predicates)))
        object.__setattr__(self, "states", MappingProxyType(dict(self.states)))
        object.__setattr__(self, "transitions", transitions)

        index: dict[tuple[str, str], list[Transition]] = {}

        for transition in transitions:
            action = transition.action

            if action is None:
                continue

            key = (transition.from_state.id, action.id)
            index.setdefault(key, []).append(transition)

        frozen_index = MappingProxyType({key: tuple(candidates) for key, candidates in index.items()})
        object.__setattr__(self, "_transition_index", frozen_index)

    def transitions_for(self, state_id: str, action_id: str) -> tuple[Transition, ...]:
        return self._transition_index.get((state_id, action_id), ())


@dataclass
class ProcessInstance:
    obj: CustomValue
    template: ProcessTemplate
    state: State
    last_action: str | None = None
