from abc import ABC, abstractmethod
from collections.abc import Mapping
from dataclasses import dataclass, field
from types import MappingProxyType

from ..domain.objects import ObjectId
from ..domain.objects.messages import ProcessEvent
from ..domain.processes import Action, ProcessInstance


class Result(ABC):
    pass


@dataclass(frozen=True)
class ActionPreview:
    action: Action
    allowed_by_role: bool
    has_transition_from_state: bool
    condition_met: bool
    target_states: tuple[str, ...]
    reason: str | None = None

    @property
    def executable(self) -> bool:
        return (
            self.allowed_by_role
            and self.has_transition_from_state
            and self.condition_met
            and self.reason is None
        )


@dataclass(frozen=True, kw_only=True)
class CanStartResult(Result):
    allowed: bool
    reason: str | None = None


@dataclass(frozen=True, kw_only=True)
class ListActionsResult(Result):
    actions: tuple[ActionPreview, ...]


@dataclass(frozen=True, kw_only=True)
class ListInstancesResult(Result):
    instances: Mapping[ObjectId, ProcessInstance]

    def __post_init__(self) -> None:
        object.__setattr__(self, "instances", MappingProxyType(dict(self.instances)))


@dataclass(frozen=True, kw_only=True)
class OperationResult(Result):
    operation: str
    user_id: str | None
    object_id: ObjectId
    state_before: str | None
    state_after: str | None
    reason: str | None = None
    action_id: str | None = None
    events: tuple[ProcessEvent, ...] = ()

    @property
    @abstractmethod
    def status(self) -> str: ...


@dataclass(frozen=True, kw_only=True)
class AcceptedResult(OperationResult):
    status: str = field(init=False, default="accepted")


@dataclass(frozen=True, kw_only=True)
class RejectedResult(OperationResult):
    status: str = field(init=False, default="rejected")


@dataclass(frozen=True, kw_only=True)
class ErrorResult(OperationResult):
    status: str = field(init=False, default="error")
