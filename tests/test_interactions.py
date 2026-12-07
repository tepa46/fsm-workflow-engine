from copy import deepcopy
import json
from pathlib import Path

import pytest
import yaml

from fsm_workflow_engine import ConditionEvaluator, ConfigParseError, WorkflowSession, load_config
from fsm_workflow_engine.api import WorkflowWebService


CONFIG = Path(__file__).resolve().parents[1] / "configs/3-1-2/interacting_orders.yaml"


@pytest.fixture
def config():
    return yaml.safe_load(CONFIG.read_text(encoding="utf-8"))


def start_participants(session):
    assert session.start_process("ivanov", "order-1").result == "accepted"
    assert session.start_process("petrov", "company-1").result == "accepted"


def prepare_order(session):
    start_participants(session)
    assert session.run_action("petrov", "company-1", "approve").result == "accepted"
    assert session.run_action("ivanov", "order-1", "submit").result == "accepted"


def test_full_interaction_and_audit(tmp_path):
    path = tmp_path / "audit.jsonl"
    session = WorkflowSession.from_yaml(CONFIG, audit_log_path=path)
    start_participants(session)
    api = WorkflowWebService(session)
    assert not api.list_actions("ivanov", "order-1")[0]["executable"]
    assert session.run_action("ivanov", "order-1", "submit").result == "rejected"
    assert session.run_action("petrov", "company-1", "approve").result == "accepted"
    assert session.instances["order-1"].state.id == "preparing"
    assert api.list_actions("ivanov", "order-1")[0]["executable"]
    assert session.run_action("ivanov", "order-1", "submit").result == "accepted"

    source = session.run_action("petrov", "company-1", "revise")
    event = session.entries[-1]
    assert source.result == event.result == "accepted"
    assert (event.entry_type, event.event_name, event.caused_by) == ("event", "customer_changed", source.id)
    assert (event.source_object, event.object_id, event.user) == ("company-1", "order-1", None)
    assert (event.state_before, event.state_after) == ("ready", "preparing")
    assert session.instances["order-1"].last_action == "submit"
    assert api.get_snapshot()["logs"][-1] == event.to_dict()
    assert json.loads(path.read_text().splitlines()[-1]) == event.to_dict()

    assert session.run_action("ivanov", "order-1", "submit").result == "rejected"
    assert session.run_action("petrov", "company-1", "approve").result == "accepted"
    assert session.run_action("ivanov", "order-1", "submit").result == "accepted"
    assert session.run_action("ivanov", "order-1", "confirm").state_after == "done"


@pytest.mark.parametrize(("field", "op", "value", "aggregate", "links", "started", "negated", "expected"), [
    ("state", "!=", "verified", "all", None, True, False, False),
    ("state", "!=", "verified", "all", [], True, True, True),
    ("state", "!=", "verified", "any", ["company-1"], False, False, False),
    ("state", "=", "checking", "all", ["company-1"], True, False, True),
    ("last_action", "!=", "approve", "all", ["company-1"], True, False, False),
    ("state", "=", "checking", "all", ["company-1", "company-2"], True, False, False),
    ("state", "=", "checking", "any", ["company-1", "company-2"], True, False, True),
    ("state", "!=", "verified", "exactly_one", ["company-1", "company-2"], True, False, True),
])
def test_linked_predicate(config, field, op, value, aggregate, links, started, negated, expected):
    config["objects"].append({"id": "company-2", "class": "company"})
    config["objects"][0]["links"] = {} if links is None else {"customer": links}
    order = config["processes"][0]
    order["predicates"][1].update(field=field, operator=op, value=value, aggregate=aggregate)
    order["transitions"][0]["condition"] = [[{"predicate": "customer_verified", "negated": negated}]]
    evaluator = ConditionEvaluator(aggregators={"exactly_one": lambda results: sum(results) == 1})
    session = WorkflowSession.from_dict(config, evaluator=evaluator)
    session.start_process("ivanov", "order-1")
    if started:
        session.start_process("petrov", "company-1")

    assert session.list_actions("ivanov", "order-1")[0].executable is expected
    assert (session.run_action("ivanov", "order-1", "submit").result == "accepted") is expected


@pytest.mark.parametrize("links", [{}, {"nobody": []}])
def test_all_emit_links_are_checked_before_commit(config, links):
    config["objects"][1]["links"].update(links)
    config["processes"][1]["transitions"][1]["emit"].append({"event": "late", "to_link": "nobody"})
    session = WorkflowSession.from_dict(config)
    prepare_order(session)

    preview = next(a for a in session.list_actions("petrov", "company-1") if a.action.id == "revise")
    assert not preview.executable
    entry = session.run_action("petrov", "company-1", "revise")
    assert entry.result == "rejected" and entry.reason == preview.reason
    assert session.instances["company-1"].state.id == "verified"
    assert session.instances["company-1"].last_action == "approve"
    assert session.instances["order-1"].state.id == "ready"
    assert not any(e.entry_type == "event" for e in session.entries)


@pytest.mark.parametrize(("failure", "status"), [
    ("not_started", "rejected"), ("final", "rejected"), ("wrong_source", "rejected"),
    ("no_handler", "rejected"), ("condition_false", "rejected"), ("ambiguous", "error"),
    ("evaluation_error", "error"), ("missing_emit_link", "rejected"),
])
def test_failed_delivery_does_not_block_another_recipient(config, failure, status):
    order = config["processes"][0]
    bad_class = deepcopy(config["classes"][0])
    bad_class["id"] = "other_order"
    config["classes"].append(bad_class)
    bad_order = deepcopy(order)
    bad_order.update(id="other_flow", **{"class": "other_order"})
    config["processes"].append(bad_order)
    other = deepcopy(config["objects"][0])
    other.update(id="order-2", **{"class": "other_order"})
    config["objects"].append(other)
    config["objects"][1]["links"]["orders"].insert(0, "order-2")
    handler = bad_order["transitions"][-1]
    if failure == "wrong_source":
        handler["source_link"] = "unauthorized"
    elif failure == "no_handler":
        handler["on_event"] = "other_event"
    elif failure == "ambiguous":
        bad_order["transitions"].append(deepcopy(handler))
    elif failure == "condition_false":
        handler["condition"] = [[{"predicate": "customer_approved"}]]
    elif failure == "evaluation_error":
        bad_order["predicates"][1]["aggregate"] = "broken"
        handler["condition"] = [[{"predicate": "customer_verified"}]]
        bad_order["transitions"][0].pop("condition")
    elif failure == "missing_emit_link":
        handler["emit"] = [{"event": "unexpected", "to_link": "empty"}]

    def broken(results):
        raise ValueError("Ошибка агрегирования")

    session = WorkflowSession.from_dict(config, evaluator=ConditionEvaluator(aggregators={"broken": broken}))
    prepare_order(session)
    if failure != "not_started":
        session.start_process("ivanov", "order-2")
        assert session.run_action("ivanov", "order-2", "submit").result == "accepted"
        if failure == "final":
            session.run_action("ivanov", "order-2", "confirm")
    before = session.instances.get("order-2")
    offset = len(session.entries)
    source = session.run_action("petrov", "company-1", "revise")
    parent, failed, accepted = session.entries[offset:]
    assert parent == source and source.result == "accepted"
    assert session.instances["company-1"].state.id == "checking"
    assert failed.object_id == "order-2" and failed.result == status and failed.reason
    assert session.instances.get("order-2") == before
    assert failed.state_before == failed.state_after == (before.state.id if before else None)
    assert accepted.object_id == "order-1" and accepted.state_after == "preparing"
    assert failed.caused_by == accepted.caused_by == source.id


def test_cascade_fifo_and_immediate_parent(config):
    second = deepcopy(config["objects"][0])
    second["id"] = "order-2"
    config["objects"].append(second)
    config["objects"][1]["links"]["orders"].append("order-2")
    config["processes"][0]["transitions"][-1]["emit"] = [{"event": "returned", "to_link": "customer"}]
    config["processes"][1]["transitions"].append({
        "from": "checking", "to": "verified", "on_event": "returned", "source_link": "orders",
    })
    session = WorkflowSession.from_dict(config)
    prepare_order(session)
    session.start_process("ivanov", "order-2")
    session.run_action("ivanov", "order-2", "submit")

    offset = len(session.entries)
    session.run_action("petrov", "company-1", "revise")
    root, first, second, child1, child2 = session.entries[offset:]
    assert [(e.object_id, e.result) for e in (first, second, child1, child2)] == [
        ("order-1", "accepted"), ("order-2", "accepted"), ("company-1", "accepted"), ("company-1", "rejected"),
    ]
    assert first.caused_by == second.caused_by == root.id
    assert child1.caused_by == first.id and child2.caused_by == second.id
    assert session.instances["company-1"].state.id == "verified"
    assert session.instances["company-1"].last_action == "revise"


@pytest.mark.parametrize("patch", [
    {"operator": "filled"}, {"operator": None}, {"value": None}, {"aggregate": None},
    {"aggregate": "unknown"}, {"field": "missing"},
])
def test_invalid_process_predicate(config, patch):
    config["processes"][0]["predicates"][1].update(patch)
    with pytest.raises(ConfigParseError):
        load_config(config)


@pytest.mark.parametrize("patch", [{"action": "submit"}, {"source_link": None}, {"on_event": None}])
def test_invalid_event_handler(config, patch):
    config["processes"][0]["transitions"][-1].update(patch)
    with pytest.raises(ConfigParseError):
        load_config(config)


def test_recipient_condition_uses_recipient_values_and_source_latest_state(config):
    order = config["processes"][0]
    checking = {"id": "checking", "kind": "process", "link": "customer", "field": "state",
                "operator": "=", "value": "checking", "aggregate": "all"}
    order["predicates"].append(checking)
    order["transitions"][-1]["condition"] = [[{"predicate": "amount_valid"}, {"predicate": "checking"}]]
    session = WorkflowSession.from_dict(config)
    prepare_order(session)

    assert session.run_action("petrov", "company-1", "revise").result == "accepted"
    assert session.entries[-1].state_after == "preparing"


def test_rejected_role_cannot_emit(config):
    session = WorkflowSession.from_dict(config)
    prepare_order(session)
    offset = len(session.entries)

    entry = session.run_action("ivanov", "company-1", "revise")

    assert entry.result == "rejected"
    assert session.entries[offset:] == [entry]
    assert session.instances["company-1"].last_action == "approve"
    assert session.instances["order-1"].state.id == "ready"
