from dataclasses import dataclass

from ..objects import ObjectId


@dataclass(frozen=True)
class ProcessEvent:
    name: str
    source: ObjectId
    recipient: ObjectId
