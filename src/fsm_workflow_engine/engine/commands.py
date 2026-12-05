from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import TYPE_CHECKING, Generic, TypeVar

from ..domain.objects import ObjectId
from ..domain.objects.messages import ProcessEvent
from .results import CanStartResult, ListActionsResult, ListInstancesResult, OperationResult, Result

if TYPE_CHECKING:
    from ._runtime import ProcessEngine


T = TypeVar("T", bound=Result, covariant=True)


class Command(ABC, Generic[T]):
    @abstractmethod
    def execute(self, receiver: ProcessEngine) -> T: ...


class OperationCommand(Command[OperationResult]):
    pass


class QueryCommand(Command[T]):
    pass


@dataclass(frozen=True, kw_only=True)
class StartProcessCommand(OperationCommand):
    user_id: str
    object_id: ObjectId

    def execute(self, receiver: ProcessEngine) -> OperationResult:
        return receiver.start(user_id=self.user_id, object_id=self.object_id)


@dataclass(frozen=True, kw_only=True)
class RunActionCommand(OperationCommand):
    user_id: str
    object_id: ObjectId
    action_id: str

    def execute(self, receiver: ProcessEngine) -> OperationResult:
        return receiver.act(user_id=self.user_id, object_id=self.object_id, action_id=self.action_id)


@dataclass(frozen=True, kw_only=True)
class CanStartCommand(QueryCommand[CanStartResult]):
    user_id: str
    object_id: ObjectId

    def execute(self, receiver: ProcessEngine) -> CanStartResult:
        return receiver.can_start(user_id=self.user_id, object_id=self.object_id)


@dataclass(frozen=True, kw_only=True)
class ListActionsCommand(QueryCommand[ListActionsResult]):
    user_id: str
    object_id: ObjectId

    def execute(self, receiver: ProcessEngine) -> ListActionsResult:
        return receiver.list_actions(user_id=self.user_id, object_id=self.object_id)


class ListInstancesCommand(QueryCommand[ListInstancesResult]):
    def execute(self, receiver: ProcessEngine) -> ListInstancesResult:
        return ListInstancesResult(instances=receiver.instances)


@dataclass(frozen=True)
class _DeliverEventCommand(Command[OperationResult]):
    event: ProcessEvent

    def execute(self, receiver: ProcessEngine) -> OperationResult:
        return receiver.deliver(self.event)
