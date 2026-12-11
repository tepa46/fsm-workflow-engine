from abc import ABC, abstractmethod
from collections.abc import Mapping
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Literal

from ..domain.objects import CustomValue, GroundValue, ObjectId
from ..domain.processes import Action, ProcessEvent, ProcessInstance


OperationKind = Literal["start", "action", "event", "update_parameter"]
OperationStatus = Literal["accepted", "rejected", "error"]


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
class ListObjectsResult(Result):
    objects: Mapping[ObjectId, CustomValue]

    def __post_init__(self) -> None:
        object.__setattr__(self, "objects", MappingProxyType(dict(self.objects)))


@dataclass(frozen=True)
class ParameterChange:
    before: GroundValue | None
    after: GroundValue


@dataclass(frozen=True, kw_only=True)
class OperationResult(Result):
    operation: OperationKind
    user_id: str | None
    object_id: ObjectId
    state_before: str | None
    state_after: str | None
    reason: str | None
    action_id: str | None = None
    parameter_id: str | None = None

    @property
    @abstractmethod
    def status(self) -> OperationStatus: ...


@dataclass(frozen=True, kw_only=True)
class AcceptedResult(OperationResult):
    status: Literal["accepted"] = field(init=False, default="accepted")
    reason: None = field(init=False, default=None)
    events: tuple[ProcessEvent, ...] = ()
    parameter_change: ParameterChange | None = None


@dataclass(frozen=True, kw_only=True)
class RejectedResult(OperationResult):
    status: Literal["rejected"] = field(init=False, default="rejected")
    reason: str


@dataclass(frozen=True, kw_only=True)
class ErrorResult(OperationResult):
    status: Literal["error"] = field(init=False, default="error")
    reason: str
