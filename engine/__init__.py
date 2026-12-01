from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path

from audit import AuditLog, JsonLinesLog, MemoryLog
from conditions import ConditionEvaluator
from models import (
    Action,
    Command,
    CustomValue,
    ListType,
    LogEntry,
    ObjectId,
    ProcessInstance,
    ProcessTemplate,
    Role,
    State,
    User,
    Value,
)
from parser import ConfigParseError, ParsedConfig, load_config, load_config_yaml
from session import ActionAvailability, ObjectSummary, WorkflowSession

_engine_spec = spec_from_file_location("_fsm_engine_module", Path(__file__).with_name("engine.py"))
if _engine_spec is None or _engine_spec.loader is None:
    raise ImportError("Cannot load engine.py")
_engine_mod = module_from_spec(_engine_spec)
_engine_spec.loader.exec_module(_engine_mod)
ProcessEngine = _engine_mod.ProcessEngine

__all__ = [
    "Action",
    "ActionAvailability",
    "AuditLog",
    "Command",
    "ConditionEvaluator",
    "ConfigParseError",
    "CustomValue",
    "JsonLinesLog",
    "ListType",
    "LogEntry",
    "MemoryLog",
    "ObjectId",
    "ObjectSummary",
    "ParsedConfig",
    "ProcessEngine",
    "ProcessInstance",
    "ProcessTemplate",
    "Role",
    "State",
    "User",
    "Value",
    "WorkflowSession",
    "load_config",
    "load_config_yaml",
]
