from collections import deque
from collections.abc import Mapping
from threading import RLock
from typing import TypeVar, overload
from uuid import uuid4

from ..audit import AuditLog, LogEntry
from ..domain.objects import CustomValue, ObjectId
from ..domain.processes import ProcessTemplate, User
from ..evaluation import ConditionEvaluator
from ._runtime import ProcessEngine
from .commands import OperationCommand, QueryCommand, RunActionCommand, _DeliverEventCommand
from .results import AcceptedResult, OperationResult, Result

T = TypeVar("T", bound=Result)


class ProcessService:
    def __init__(
        self,
        *,
        objects: Mapping[ObjectId, CustomValue],
        users: Mapping[str, User],
        templates: Mapping[str, ProcessTemplate],
        evaluator: ConditionEvaluator,
        logger: AuditLog,
    ) -> None:
        self._engine = ProcessEngine(objects=objects, users=users, templates=templates, evaluator=evaluator)
        self._logger = logger
        self._lock = RLock()

    @overload
    def execute(self, command: OperationCommand) -> LogEntry: ...

    @overload
    def execute(self, command: QueryCommand[T]) -> T: ...

    def execute(self, command: OperationCommand | QueryCommand[T]) -> LogEntry | T:
        with self._lock:
            if isinstance(command, QueryCommand):
                return command.execute(self._engine)
            if not isinstance(command, OperationCommand):
                raise TypeError("Ожидается пользовательская команда или запрос")

            result = command.execute(self._engine)
            entry = self._record_command_result(result, command.metadata if isinstance(command, RunActionCommand) else None)
            if not isinstance(result, AcceptedResult):
                return entry

            pending = deque((event, entry.id) for event in result.events)

            while pending:
                event, parent_id = pending.popleft()
                delivery = _DeliverEventCommand(event).execute(self._engine)
                record = LogEntry(
                    id=uuid4().hex,
                    entry_type="event",
                    result=delivery.status,
                    event_name=event.name,
                    source_object=event.source,
                    object_id=event.recipient,
                    state_before=delivery.state_before,
                    state_after=delivery.state_after,
                    reason=delivery.reason,
                    caused_by=parent_id,
                )
                self._logger.record(record)
                if isinstance(delivery, AcceptedResult):
                    pending.extend((child, record.id) for child in delivery.events)

            return entry

    def _record_command_result(self, result: OperationResult, metadata: Mapping[str, str] | None) -> LogEntry:
        payload = {"type": result.operation, "user": result.user_id, "object": result.object_id}

        if result.action_id is not None:
            payload["action"] = result.action_id
        changes = None
        if result.parameter_id is not None:
            payload["parameter"] = result.parameter_id
            if isinstance(result, AcceptedResult) and (change := result.parameter_change) is not None:
                changes = {result.parameter_id: {
                    "before": change.before.value if change.before is not None else None,
                    "after": change.after.value,
                }}

        entry = LogEntry(
            id=uuid4().hex,
            entry_type="command",
            result=result.status,
            command=payload,
            user=result.user_id,
            object_id=result.object_id if isinstance(result.object_id, str) else None,
            state_before=result.state_before,
            state_after=result.state_after,
            reason=result.reason,
            parameter_changes=changes,
            metadata=metadata,
        )

        self._logger.record(entry)

        return entry
