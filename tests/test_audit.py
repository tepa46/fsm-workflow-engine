from decimal import Decimal
import json

import pytest

from audit import JsonLinesLog
from engine import ProcessEngine
from models import Command, CustomType, CustomValue, LogEntry, ObjectId, ProcessTemplate, State, User


def test_jsonl_records_accepted_rejected_and_invalid_commands(tmp_path):
    path = tmp_path / "workflow.jsonl"
    order_type = CustomType("order", "Заказ")
    order = CustomValue(ObjectId("order-1"), order_type)
    state = State("draft", "Черновик", is_initial=True)
    template = ProcessTemplate("flow", "Процесс", order_type, state, create_roles=frozenset({"creator"}))
    user = User("user-1", "Иван", frozenset({"creator"}))
    engine = ProcessEngine(
        {order.id: order}, {user.id: user}, {order_type.id: template}, audit=JsonLinesLog(path),
    )

    engine.execute(Command("start", user.id, order.id))
    engine.execute(Command("start", user.id, order.id))
    engine.execute(Command("action", user.id, order.id))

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


def test_audit_failure_does_not_commit_start(tmp_path):
    order_type = CustomType("order", "Заказ")
    order = CustomValue(ObjectId("order-1"), order_type)
    state = State("draft", "Черновик")
    user = User("user-1", "Иван", frozenset({"creator"}))
    template = ProcessTemplate("flow", "Процесс", order_type, state, create_roles=user.roles)
    missing = tmp_path / "missing"
    engine = ProcessEngine(
        {order.id: order}, {user.id: user}, {order_type.id: template}, audit=JsonLinesLog(missing / "log.jsonl"),
    )
    command = Command("start", user.id, order.id)

    with pytest.raises(FileNotFoundError):
        engine.execute(command)

    assert order.id not in engine.instances
    missing.mkdir()
    assert engine.execute(command).result == "accepted"
