from dataclasses import dataclass
from typing import Any

from ..domain.objects import ObjectId


@dataclass(frozen=True)
class ObjectSummary:
    object_id: ObjectId
    class_id: str
    class_title: str
    has_template: bool
    template_id: str | None
    running: bool
    state_id: str | None
    state_title: str | None
    is_final: bool
    last_action: str | None
    values: dict[str, Any]
    links: dict[str, list[str]]
