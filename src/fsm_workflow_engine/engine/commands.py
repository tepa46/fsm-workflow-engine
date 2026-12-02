"""Исполняемые команды с привязанным получателем."""

from abc import ABC, abstractmethod
from dataclasses import dataclass

from ..objects import ObjectId
from .process_engine import ProcessEngine
from .results import OperationResult


@dataclass(frozen=True, kw_only=True)
class Command(ABC):
    receiver: ProcessEngine
    user_id: str
    object_id: ObjectId

    @abstractmethod
    def execute(self) -> OperationResult: ...


@dataclass(frozen=True, kw_only=True)
class StartProcessCommand(Command):
    def execute(self) -> OperationResult:
        return self.receiver.start(user_id=self.user_id, object_id=self.object_id)


@dataclass(frozen=True, kw_only=True)
class RunActionCommand(Command):
    action_id: str

    def execute(self) -> OperationResult:
        return self.receiver.act(
            user_id=self.user_id,
            object_id=self.object_id,
            action_id=self.action_id,
        )
