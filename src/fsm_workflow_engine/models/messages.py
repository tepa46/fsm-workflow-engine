"""Сообщения сервиса и записи журнала."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Any


@dataclass(frozen=True)
class ServiceMessage:
    event: str
    payload: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        object.__setattr__(self, "payload", MappingProxyType(dict(self.payload)))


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
