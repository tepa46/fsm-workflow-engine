from __future__ import annotations

from pathlib import Path
from typing import Any

from ..services import WorkflowSession


class WorkflowWebService:
    """Тонкий адаптер поверх WorkflowSession для будущего HTTP/WebSocket API."""

    def __init__(self, session: WorkflowSession) -> None:
        self._session = session

    @classmethod
    def from_yaml(
        cls,
        config_path: str | Path,
        *,
        audit_log_path: str | Path | None = None,
    ) -> WorkflowWebService:
        return cls(WorkflowSession.from_yaml(config_path, audit_log_path=audit_log_path))

    def get_snapshot(self) -> dict[str, Any]:
        return self._session.snapshot()

    def describe_object(self, object_id: str) -> dict[str, Any]:
        summary = self._session.describe_object(object_id)
        return {
            "id": str(summary.object_id),
            "class_id": summary.class_id,
            "class_title": summary.class_title,
            "has_template": summary.has_template,
            "template_id": summary.template_id,
            "running": summary.running,
            "state_id": summary.state_id,
            "state_title": summary.state_title,
            "is_final": summary.is_final,
            "last_action": summary.last_action,
            "values": summary.values,
            "links": summary.links,
        }

    def list_actions(self, user_id: str, object_id: str) -> list[dict[str, Any]]:
        return [
            {
                "id": item.action.id,
                "title": item.action.title,
                "allowed_by_role": item.allowed_by_role,
                "has_transition_from_state": item.has_transition_from_state,
                "condition_met": item.condition_met,
                "executable": item.executable,
                "target_states": list(item.target_states),
                "reason": item.reason,
            }
            for item in self._session.list_actions(user_id, object_id)
        ]

    def start(self, user_id: str, object_id: str) -> dict[str, Any]:
        entry = self._session.start_process(user_id, object_id)
        return self._entry_to_dict(entry)

    def act(self, user_id: str, object_id: str, action_id: str) -> dict[str, Any]:
        entry = self._session.run_action(user_id, object_id, action_id)
        return self._entry_to_dict(entry)

    def reset(self) -> dict[str, Any]:
        self._session.reset()
        return self._session.snapshot()

    def reload(self, config_path: str | Path | None = None) -> dict[str, Any]:
        self._session.reload_yaml(config_path)
        return self._session.snapshot()

    @staticmethod
    def _entry_to_dict(entry: Any) -> dict[str, Any]:
        return {
            "id": entry.id,
            "entry_type": entry.entry_type,
            "result": entry.result,
            "user": entry.user,
            "object_id": entry.object_id,
            "state_before": entry.state_before,
            "state_after": entry.state_after,
            "reason": entry.reason,
            "command": dict(entry.command) if entry.command is not None else None,
        }
