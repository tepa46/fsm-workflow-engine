"""Persist TUI audit records without interrupting command execution."""

from collections import deque
from collections.abc import Iterable
from pathlib import Path

from ..audit import LogEntry
from ..audit.audit import JsonLinesLog


class AuditPathError(Exception):
    """The requested audit file cannot be opened at startup."""


class TerminalAudit:
    def __init__(self, path: str | Path) -> None:
        path = Path(path)
        try:
            with path.open("a", encoding="utf-8"):
                pass
        except OSError as exc:
            raise AuditPathError(f"Не удалось открыть журнал {path}: {exc.strerror or exc}") from exc

        self._sink = JsonLinesLog(path)
        self._pending: deque[LogEntry] = deque()
        self.error: OSError | None = None

    @property
    def pending_count(self) -> int:
        return len(self._pending)

    def enqueue(self, entries: Iterable[LogEntry]) -> None:
        self._pending.extend(entries)

    def flush(self) -> None:
        while self._pending:
            try:
                self._sink.record(self._pending[0])
            except OSError as exc:
                self.error = exc
                return
            self._pending.popleft()
        self.error = None
