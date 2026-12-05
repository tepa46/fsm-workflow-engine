"""Сессия исполнения процессов для пользовательских интерфейсов."""

from .session import WorkflowSession
from .views import ObjectSummary

__all__ = ["ObjectSummary", "WorkflowSession"]
