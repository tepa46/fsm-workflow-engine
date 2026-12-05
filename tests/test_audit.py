from decimal import Decimal
import json

import pytest

from fsm_workflow_engine import ParsedConfig, WorkflowSession
from fsm_workflow_engine.audit import JsonLinesLog, LogEntry
from fsm_workflow_engine.engine import (
    ProcessEngine,
    ProcessService,
    ProcessTemplate,
    Role,
    RunActionCommand,
    StartProcessCommand,
    State,
    User,
)
from fsm_workflow_engine.evaluation import ConditionEvaluator
from fsm_workflow_engine.objects import CustomType, CustomValue, ObjectId


def test_jsonl_records_accepted_rejected_and_invalid_commands(tmp_path):
    path = tmp_path / "workflow.jsonl"
    order_type = CustomType("order", "Заказ")
    order = CustomValue(ObjectId("order-1"), order_type)
    state = State("draft", "Черновик", is_initial=True)
    template = ProcessTemplate("flow", "Процесс", order_type, state, create_roles=frozenset({"creator"}))
    user = User("user-1", "Иван", frozenset({"creator"}))
    engine = ProcessEngine(
        objects={order.id: order},
        users={user.id: user},
        templates={order_type.id: template},
        evaluator=ConditionEvaluator(),
    )

    service = ProcessService(logger=JsonLinesLog(path))
    start = StartProcessCommand(receiver=engine, user_id=user.id, object_id=order.id)
    invalid_action = RunActionCommand(receiver=engine, user_id=user.id, object_id=order.id, action_id="")

    service.set_command(start)
    service.execute_command()
    service.execute_command()

    service.set_command(invalid_action)
    service.execute_command()

    entries = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
    assert [entry["result"] for entry in entries] == ["accepted", "rejected", "error"]
    assert entries[0]["command"] == {"type": "start", "user": user.id, "object": order.id}
    assert [entry["state_before"] for entry in entries] == [None, "draft", "draft"]
    assert [entry["state_after"] for entry in entries] == ["draft", "draft", "draft"]
    assert entries[0]["reason"] is None
    assert all(entry["reason"] for entry in entries[1:])


def test_jsonl_preserves_decimal_precision(tmp_path):
    path = tmp_path / "workflow.jsonl"
    log = JsonLinesLog(path)
    log.record(LogEntry("entry", "command", "accepted", command={"amount": Decimal("12.3400")}))

    entry = json.loads(path.read_text(encoding="utf-8"))
    assert entry["command"]["amount"] == "12.3400"


def test_start_remains_applied_after_audit_failure(tmp_path):
    order_type = CustomType("order", "Заказ")
    order = CustomValue(ObjectId("order-1"), order_type)
    state = State("draft", "Черновик")
    user = User("user-1", "Иван", frozenset({"creator"}))
    template = ProcessTemplate("flow", "Процесс", order_type, state, create_roles=user.roles)
    missing = tmp_path / "missing"
    config = ParsedConfig(
        classes={order_type.id: order_type},
        objects={order.id: order},
        roles={"creator": Role("creator", "Создатель")},
        users={user.id: user},
        templates={order_type.id: template},
    )
    session = WorkflowSession(config, audit_log_path=missing / "log.jsonl")

    with pytest.raises(FileNotFoundError):
        session.start_process(user.id, order.id)

    assert session.instances[order.id].state.id == "draft"
    assert session.entries == []

    missing.mkdir()
    entry = session.start_process(user.id, order.id)

    assert entry.result == "rejected"
    assert entry.reason == "Процесс уже запущен"
    assert (entry.state_before, entry.state_after) == ("draft", "draft")
    assert session.entries == [entry]
