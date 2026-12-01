from dataclasses import replace
from decimal import Decimal

import pytest

from audit import MemoryLog
from engine import ProcessEngine
from models import (
    DECIMAL,
    INTEGER,
    Action,
    Command,
    CustomType,
    CustomValue,
    ListType,
    Literal,
    Max,
    Min,
    ObjectId,
    Parameter,
    Predicate,
    ProcessTemplate,
    State,
    Transition,
    User,
    Value,
)

ORDER_ID = ObjectId("order-1")
USERS = {
    "manager": User("manager", "Менеджер", frozenset({"manager"})),
    "reviewer": User("reviewer", "Согласующий", frozenset({"reviewer", "observer"})),
}


@pytest.fixture
def workflow():
    base = CustomType(
        "base_order", "Базовый заказ",
        [Parameter("amount", "Сумма", DECIMAL, constraints=(Min(0), Max(1000)))],
    )
    item = CustomType(
        "order_item", "Позиция",
        [Parameter("quantity", "Количество", INTEGER, default=Value(INTEGER, 1), constraints=(Min(1),))],
    )
    items_type = ListType(item)
    order = CustomType(
        "supply_order",
        "Заказ на поставку",
        [
            Parameter("amount", "Сумма заказа", DECIMAL, constraints=(Min(100), Max(500))),
            Parameter("items", "Позиции", items_type),
            Parameter("urgent", "Срочный", INTEGER, default=Value(INTEGER, 1)),
            Parameter("hold", "Приостановлен", INTEGER),
        ],
        parent=base,
    )
    item_obj = CustomValue(ObjectId("item-1"), item)
    obj = CustomValue(
        ORDER_ID, order,
        {"amount": Value(DECIMAL, Decimal("200")), "items": Value(items_type, (item_obj,))},
    )
    states = {
        state_id: State(state_id, state_id, roles=frozenset({role}), is_final=state_id == "done")
        for state_id, role in (
            ("registration", "manager"),
            ("composition", "reviewer"),
            ("price", "reviewer"),
            ("delivery", "reviewer"),
            ("payment", "reviewer"),
            ("decision", "reviewer"),
            ("execution", "reviewer"),
            ("done", "reviewer"),
        )
    }
    states["registration"] = replace(states["registration"], is_initial=True)
    actions = {
        action_id: Action(action_id, action_id)
        for action_id in ("finish", "agree", "correct", "execute")
    }
    predicates = {
        pred.id: pred
        for pred in (
            Predicate("amount_in_range", "param", path="amount", operator="in_range"),
            Predicate("item_quantities_valid", "param", path="items.quantity", operator="in_range", aggregate="all"),
            Predicate("urgent", "param", path="urgent", operator="=", value=1),
            Predicate("hold", "param", path="hold", operator="filled"),
        )
    }
    condition = (
        (Literal(predicates["amount_in_range"]), Literal(predicates["item_quantities_valid"])),
        (Literal(predicates["urgent"]), Literal(predicates["hold"], negated=True)),
    )
    transitions = tuple(
        Transition(
            states[source],
            states[target],
            actions[action],
            condition if source == "composition" else (),
        )
        for source, action, target in (
            ("registration", "finish", "composition"),
            ("composition", "agree", "price"),
            ("price", "correct", "composition"),
            ("price", "agree", "delivery"),
            ("delivery", "agree", "payment"),
            ("payment", "agree", "decision"),
            ("decision", "execute", "execution"),
            ("execution", "finish", "done"),
        )
    )
    template = ProcessTemplate(
        "supply_order_flow", "Поставка", order, states["registration"],
        create_roles=frozenset({"manager"}), actions=actions, predicates=predicates,
        states=states, transitions=transitions,
    )
    return obj, template


@pytest.fixture
def audit():
    return MemoryLog()


def make_engine(workflow, audit):
    obj, template = workflow
    return ProcessEngine({obj.id: obj}, USERS, {template.target_class.id: template}, audit=audit)


def assert_entry(engine, audit, command, status, before, after, *, reason=None):
    count = len(audit.entries)
    entry = engine.execute(command)

    assert len(audit.entries) == count + 1
    assert audit.entries[-1] is entry
    assert entry.entry_type == "command"
    assert entry.result == status
    expected_command = {"type": command.type, "user": command.user_id, "object": command.object_id}
    if command.action_id is not None:
        expected_command["action"] = command.action_id
    assert entry.command == expected_command
    assert entry.user == command.user_id
    assert entry.object_id == command.object_id
    assert (entry.state_before, entry.state_after) == (before, after)
    instance = engine.instances.get(command.object_id)
    assert (instance.state.id if instance else None) == after
    if reason is None:
        assert entry.reason is None
    else:
        assert reason in entry.reason
    return entry


def enter_composition(engine):
    assert engine.execute(Command("start", "manager", ORDER_ID)).result == "accepted"
    assert engine.execute(Command("action", "manager", ORDER_ID, "finish")).result == "accepted"


def test_main_route_to_final_state_and_one_entry_per_command(workflow, audit):
    engine = make_engine(workflow, audit)
    assert_entry(engine, audit, Command("start", "manager", ORDER_ID), "accepted", None, "registration")
    assert engine.instances[ORDER_ID].last_action is None

    for before, user, action, after in (
        ("registration", "manager", "finish", "composition"),
        ("composition", "reviewer", "agree", "price"),
        ("price", "reviewer", "agree", "delivery"),
        ("delivery", "reviewer", "agree", "payment"),
        ("payment", "reviewer", "agree", "decision"),
        ("decision", "reviewer", "execute", "execution"),
        ("execution", "reviewer", "finish", "done"),
    ):
        assert_entry(engine, audit, Command("action", user, ORDER_ID, action), "accepted", before, after)
        assert engine.instances[ORDER_ID].last_action == action

    assert len({entry.id for entry in audit.entries}) == 8
    assert_entry(
        engine, audit, Command("action", "reviewer", ORDER_ID, "finish"),
        "rejected", "done", "done", reason="завершён",
    )
    assert_entry(
        engine, audit, Command("start", "manager", ORDER_ID),
        "rejected", "done", "done", reason="уже запущен",
    )


def test_return_to_composition(workflow, audit):
    engine = make_engine(workflow, audit)
    enter_composition(engine)
    engine.execute(Command("action", "reviewer", ORDER_ID, "agree"))

    assert_entry(
        engine, audit, Command("action", "reviewer", ORDER_ID, "correct"),
        "accepted", "price", "composition",
    )


@pytest.mark.parametrize(
    ("command", "result", "reason"),
    [
        (Command("start", "reviewer", ORDER_ID), "rejected", "Требуется"),
        (Command("start", "unknown", ORDER_ID), "rejected", "пользователь"),
        (Command("start", "manager", ObjectId("unknown")), "rejected", "объект"),
        (Command("action", "manager", ORDER_ID, "finish"), "rejected", "не запущен"),
        (Command("action", "manager", ORDER_ID), "error", "действия"),
        (Command("start", "manager", ORDER_ID, "finish"), "error", "действия"),
        (Command("unknown", "manager", ORDER_ID), "error", "Неизвестная команда"),
    ],
)
def test_failed_commands_before_start(workflow, audit, command, result, reason):
    engine = make_engine(workflow, audit)

    assert_entry(engine, audit, command, result, None, None, reason=reason)
    assert not engine.instances


@pytest.mark.parametrize(
    ("command", "reason"),
    [
        (Command("start", "manager", ORDER_ID), "уже запущен"),
        (Command("action", "manager", ORDER_ID, "agree"), "Требуется"),
        (Command("action", "reviewer", ORDER_ID, "unknown"), "недоступно"),
        (Command("action", "reviewer", ORDER_ID, "correct"), "недоступно"),
    ],
)
def test_rejection_preserves_state_and_last_action(workflow, audit, command, reason):
    engine = make_engine(workflow, audit)
    enter_composition(engine)

    assert_entry(engine, audit, command, "rejected", "composition", "composition", reason=reason)
    assert engine.instances[ORDER_ID].last_action == "finish"


def test_template_is_selected_by_exact_class(workflow, audit):
    obj, template = workflow
    parent_template = replace(template, target_class=obj.type.parent)
    engine = make_engine((obj, parent_template), audit)

    assert_entry(
        engine, audit, Command("start", "manager", ORDER_ID),
        "rejected", None, None, reason="отсутствует шаблон",
    )


@pytest.mark.parametrize(("hold", "expected", "after"), [(1, "rejected", "composition"), (None, "accepted", "price")])
def test_inherited_range_and_negated_alternative(workflow, audit, hold, expected, after):
    obj, template = workflow
    values = dict(obj.value)
    values["amount"] = Value(DECIMAL, Decimal("50"))
    values["hold"] = Value(INTEGER, hold) if hold is not None else None
    engine = make_engine((CustomValue(obj.id, obj.type, values), template), audit)
    enter_composition(engine)

    assert_entry(
        engine, audit, Command("action", "reviewer", ORDER_ID, "agree"),
        expected, "composition", after,
        reason="Условия перехода" if hold is not None else None,
    )


def test_ambiguous_transition_preserves_state_and_last_action(workflow, audit):
    obj, template = workflow
    duplicate = replace(template.transitions[1], to_state=template.states["delivery"], condition=())
    engine = make_engine((obj, replace(template, transitions=(*template.transitions, duplicate))), audit)
    enter_composition(engine)

    assert_entry(
        engine, audit, Command("action", "reviewer", ORDER_ID, "agree"),
        "error", "composition", "composition", reason="Неоднозначный",
    )
    assert engine.instances[ORDER_ID].last_action == "finish"


def test_invalid_predicate_is_logged_as_error(workflow, audit):
    obj, template = workflow
    invalid = Predicate("invalid", "param", path="items.quantity", operator="filled", aggregate="invalid")
    transition = replace(template.transitions[1], condition=((Literal(invalid),),))
    engine = make_engine((obj, replace(template, transitions=(*template.transitions, transition))), audit)
    enter_composition(engine)

    assert_entry(
        engine, audit, Command("action", "reviewer", ORDER_ID, "agree"),
        "error", "composition", "composition", reason="Неизвестный агрегатор",
    )
    assert engine.instances[ORDER_ID].last_action == "finish"


def test_process_instances_are_independent(workflow, audit):
    obj, template = workflow
    other = CustomValue(ObjectId("order-2"), obj.type, obj.value)
    engine = ProcessEngine(
        {obj.id: obj, other.id: other}, USERS, {obj.type.id: template}, audit=audit,
    )

    enter_composition(engine)
    assert_entry(engine, audit, Command("start", "manager", other.id), "accepted", None, "registration")
    assert engine.instances[ORDER_ID].state.id == "composition"
    assert engine.instances[other.id].last_action is None
