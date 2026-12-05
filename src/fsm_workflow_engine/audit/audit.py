"""Журнал результатов обработки команд."""

from collections.abc import Mapping
from dataclasses import dataclass, fields
from decimal import Decimal
import json
from pathlib import Path
from types import MappingProxyType
from typing import Any, Protocol


@dataclass(frozen=True)
class LogEntry:
    id: str
    entry_type: str
    result: str
    command: Mapping[str, Any] | None = None
    user: str | None = None
    object_id: str | None = None
    state_before: str | None = None
    state_after: str | None = None
    reason: str | None = None
    caused_by: str | None = None
    source_object: str | None = None
    event_name: str | None = None

    def __post_init__(self) -> None:
        if self.command is not None:
            object.__setattr__(self, "command", MappingProxyType(dict(self.command)))

    def to_dict(self) -> dict[str, Any]:
        data = {
            "id": self.id,
            "entry_type": self.entry_type,
            "result": self.result,
            "user": self.user,
            "object_id": self.object_id,
            "state_before": self.state_before,
            "state_after": self.state_after,
            "reason": self.reason,
            "command": dict(self.command) if self.command is not None else None,
        }
        if self.entry_type == "event":
            data.update(event_name=self.event_name, source_object=self.source_object, caused_by=self.caused_by)
        return data


class AuditLog(Protocol):
    def record(self, entry: LogEntry) -> None: ...


class CompositeAuditLog:
    def __init__(self, *sinks: AuditLog) -> None:
        self._sinks = sinks

    def record(self, entry: LogEntry) -> None:
        for sink in self._sinks:
            sink.record(entry)


class MemoryLog:
    def __init__(self) -> None:
        self.entries: list[LogEntry] = []

    def record(self, entry: LogEntry) -> None:
        self.entries.append(entry)


class JsonLinesLog:
    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)

    def record(self, entry: LogEntry) -> None:
        data = {field.name: getattr(entry, field.name) for field in fields(entry)}
        line = json.dumps(data, ensure_ascii=False, default=_json_value)
        with self.path.open("a", encoding="utf-8") as file:
            file.write(line + "\n")


def _json_value(value: object) -> object:
    if isinstance(value, Mapping):
        return dict(value)
    if isinstance(value, Decimal):
        return str(value)
    raise TypeError(f"В журнал нельзя записать значение типа {type(value).__name__}")
