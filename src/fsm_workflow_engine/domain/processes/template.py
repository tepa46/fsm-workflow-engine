from collections.abc import Mapping
from dataclasses import dataclass, field
from types import MappingProxyType

from ..conditions.expressions import Expression
from ..objects import CustomType
from .action import Action
from .state import State
from .transitions import Transition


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
    _transition_index: Mapping[tuple[str, str, str], tuple[Transition, ...]] = field(
        init=False, repr=False, compare=False,
    )

    def __post_init__(self) -> None:
        transitions = tuple(self.transitions)

        object.__setattr__(self, "create_roles", frozenset(self.create_roles))
        object.__setattr__(self, "actions", MappingProxyType(dict(self.actions)))
        object.__setattr__(self, "predicates", MappingProxyType(dict(self.predicates)))
        object.__setattr__(self, "states", MappingProxyType(dict(self.states)))
        object.__setattr__(self, "transitions", transitions)

        index: dict[tuple[str, str, str], list[Transition]] = {}

        for transition in transitions:
            if transition.action is not None:
                key = (transition.from_state.id, "action", transition.action.id)
            elif transition.on_event is not None:
                key = (transition.from_state.id, "event", transition.on_event)
            else:
                continue
            index.setdefault(key, []).append(transition)

        frozen_index = MappingProxyType({key: tuple(candidates) for key, candidates in index.items()})
        object.__setattr__(self, "_transition_index", frozen_index)

    def transitions_for(self, state_id: str, action_id: str) -> tuple[Transition, ...]:
        return self._transition_index.get((state_id, "action", action_id), ())

    def handlers_for(self, state_id: str, event: str) -> tuple[Transition, ...]:
        return self._transition_index.get((state_id, "event", event), ())
