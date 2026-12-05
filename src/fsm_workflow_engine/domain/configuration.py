from collections.abc import Mapping
from dataclasses import dataclass
from types import MappingProxyType

from .objects import CustomType, CustomValue, ObjectId
from .processes import ProcessTemplate
from .users import Role, User


@dataclass(frozen=True)
class ParsedConfig:
    classes: Mapping[str, CustomType]
    objects: Mapping[ObjectId, CustomValue]
    roles: Mapping[str, Role]
    users: Mapping[str, User]
    templates: Mapping[str, ProcessTemplate]  # ключ = target_class.id

    def __post_init__(self) -> None:
        object.__setattr__(self, "classes", MappingProxyType(dict(self.classes)))
        object.__setattr__(self, "objects", MappingProxyType(dict(self.objects)))
        object.__setattr__(self, "roles", MappingProxyType(dict(self.roles)))
        object.__setattr__(self, "users", MappingProxyType(dict(self.users)))
        object.__setattr__(self, "templates", MappingProxyType(dict(self.templates)))
