"""Журнал результатов обработки команд."""

from collections.abc import Mapping
from dataclasses import fields
from decimal import Decimal
import json
from pathlib import Path
from typing import Protocol

from ..models import LogEntry


class AuditLog(Protocol):
    def record(self, entry: LogEntry) -> None: ...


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
