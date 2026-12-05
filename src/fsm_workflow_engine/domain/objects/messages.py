"""Сообщения сервиса."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Any

from .values import ObjectId


@dataclass(frozen=True)
class ServiceMessage:
    event: str
    payload: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        object.__setattr__(self, "payload", MappingProxyType(dict(self.payload)))


@dataclass(frozen=True)
class ProcessEvent:
    name: str
    source: ObjectId
    recipient: ObjectId
