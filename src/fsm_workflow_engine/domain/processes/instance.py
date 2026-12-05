from dataclasses import dataclass

from ..objects import CustomValue
from .state import State
from .template import ProcessTemplate


@dataclass(frozen=True)
class ProcessInstance:
    obj: CustomValue
    template: ProcessTemplate
    state: State
    last_action: str | None = None
