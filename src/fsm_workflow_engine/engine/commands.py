from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Mapping
from dataclasses import dataclass
from types import MappingProxyType
from typing import TYPE_CHECKING, Generic, TypeVar

from ..domain.objects import ObjectId
from ..domain.processes import ProcessEvent
from .results import CanStartResult, ListActionsResult, ListInstancesResult, ListObjectsResult, OperationResult, Result

if TYPE_CHECKING:
    from ._runtime import ProcessEngine


T = TypeVar("T", bound=Result, covariant=True)


class Command(ABC, Generic[T]):
    @abstractmethod
    def execute(self, receiver: ProcessEngine) -> T: ...


@dataclass(frozen=True, kw_only=True)
class OperationCommand(Command[OperationResult]):
    metadata: Mapping[str, str] | None = None

    def __post_init__(self) -> None:
        if self.metadata is None:
            return
        if not isinstance(self.metadata, Mapping) or any(
            not isinstance(key, str) or not isinstance(value, str) for key, value in self.metadata.items()
        ):
            raise ValueError("Метаданные команды должны быть отображением строк в строки")
        object.__setattr__(self, "metadata", MappingProxyType(dict(self.metadata)))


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
class UpdateParameterCommand(OperationCommand):
    user_id: str
    object_id: ObjectId
    parameter_id: str
    value: object

    def execute(self, receiver: ProcessEngine) -> OperationResult:
        return receiver.update_parameter(
            user_id=self.user_id, object_id=self.object_id, parameter_id=self.parameter_id, value=self.value,
        )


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


class ListObjectsCommand(QueryCommand[ListObjectsResult]):
    def execute(self, receiver: ProcessEngine) -> ListObjectsResult:
        return ListObjectsResult(objects=receiver.objects)


@dataclass(frozen=True)
class _DeliverEventCommand(Command[OperationResult]):
    event: ProcessEvent

    def execute(self, receiver: ProcessEngine) -> OperationResult:
        return receiver.deliver(self.event)
