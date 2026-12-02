from abc import ABC, abstractmethod
from dataclasses import dataclass, field

from ..objects import ObjectId


@dataclass(frozen=True, kw_only=True)
class OperationResult(ABC):
    operation: str
    user_id: str
    object_id: ObjectId
    state_before: str | None
    state_after: str | None
    reason: str | None = None
    action_id: str | None = None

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
