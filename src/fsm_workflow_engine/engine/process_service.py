from uuid import uuid4

from ..audit import AuditLog
from ..models import LogEntry
from .commands import Command
from .results import OperationResult


class ProcessService:
    def __init__(self, *, logger: AuditLog) -> None:
        self._logger = logger
        self._command: Command | None = None

    def set_command(self, command: Command) -> None:
        self._command = command

    def execute_command(self) -> LogEntry:
        command = self._command

        if command is None:
            raise RuntimeError("Команда для выполнения не установлена")

        result = command.execute()

        return self._record_command_result(result)

    def _record_command_result(self, result: OperationResult) -> LogEntry:
        command = {"type": result.operation, "user": result.user_id, "object": result.object_id}

        if result.action_id is not None:
            command["action"] = result.action_id

        entry = LogEntry(
            id=uuid4().hex,
            entry_type="command",
            result=result.status,
            command=command,
            user=result.user_id,
            object_id=result.object_id if isinstance(result.object_id, str) else None,
            state_before=result.state_before,
            state_after=result.state_after,
            reason=result.reason,
        )

        self._logger.record(entry)

        return entry
