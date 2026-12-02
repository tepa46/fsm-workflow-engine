import operator
from dataclasses import replace
from decimal import Decimal
from functools import partial

import pytest

from fsm_workflow_engine.audit import MemoryLog
from fsm_workflow_engine.engine import (
    AcceptedResult,
    Action,
    ErrorResult,
    ProcessEngine,
    ProcessService,
    ProcessTemplate,
    RejectedResult,
    RunActionCommand,
    StartProcessCommand,
    State,
    Transition,
    User,
)
from fsm_workflow_engine.evaluation import (
    Always,
    And,
    CollectionPredicate,
    Comparison,
    ConditionEvaluator,
    Filled,
    Not,
    Or,
    ParameterPredicate,
    SatisfiesConstraints,
)
from fsm_workflow_engine.objects import (
    CustomType,
    CustomValue,
    DECIMAL,
    INTEGER,
    ListType,
    Max,
    Min,
    ObjectId,
    Parameter,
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
        "valid_amount": ParameterPredicate("amount", SatisfiesConstraints()),
        "item_quantities_valid": CollectionPredicate("items", ParameterPredicate("quantity", SatisfiesConstraints()), all),
        "urgent": ParameterPredicate("urgent", Comparison(operator.eq, 1)),
        "hold": ParameterPredicate("hold", Filled()),
    }
    condition = Or(
        And(predicates["valid_amount"], predicates["item_quantities_valid"]),
        And(predicates["urgent"], Not(predicates["hold"])),
    )
    transitions = tuple(
        Transition(
            states[source],
            states[target],
            actions[action],
            condition if source == "composition" else Always(),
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


def make_engine(workflow):
    obj, template = workflow
    return ProcessEngine(
        objects={obj.id: obj},
        users=USERS,
        templates={template.target_class.id: template},
        evaluator=ConditionEvaluator(),
    )


def start_command(engine, user_id, object_id=ORDER_ID):
    return StartProcessCommand(receiver=engine, user_id=user_id, object_id=object_id)


def action_command(engine, user_id, action_id):
    return RunActionCommand(receiver=engine, user_id=user_id, object_id=ORDER_ID, action_id=action_id)


def execute_command(audit, command):
    service = ProcessService(logger=audit)
    service.set_command(command)

    return service.execute_command()


def assert_entry(audit, command, status, before, after, *, reason=None):
    count = len(audit.entries)
    entry = execute_command(audit, command)

    assert len(audit.entries) == count + 1
    assert audit.entries[-1] is entry
    assert entry.entry_type == "command"
    assert entry.result == status
    expected_command = {
        "type": "action" if isinstance(command, RunActionCommand) else "start",
        "user": command.user_id,
        "object": command.object_id,
    }
    if isinstance(command, RunActionCommand) and command.action_id is not None:
        expected_command["action"] = command.action_id
    assert entry.command == expected_command
    assert entry.user == command.user_id
    assert entry.object_id == command.object_id
    assert (entry.state_before, entry.state_after) == (before, after)
    instance = command.receiver.instances.get(command.object_id)
    assert (instance.state.id if instance else None) == after
    if reason is None:
        assert entry.reason is None
    else:
        assert reason in entry.reason
    return entry


def enter_composition(engine, audit):
    assert execute_command(audit, start_command(engine, "manager")).result == "accepted"
    assert execute_command(audit, action_command(engine, "manager", "finish")).result == "accepted"


def test_engine_operations_return_results_and_update_state(workflow):
    engine = make_engine(workflow)

    result = engine.start(user_id="manager", object_id=ORDER_ID)

    assert result == AcceptedResult(
        operation="start",
        user_id="manager",
        object_id=ORDER_ID,
        state_before=None,
        state_after="registration",
    )
    assert engine.instances[ORDER_ID].state.id == "registration"

    rejected = engine.start(user_id="manager", object_id=ORDER_ID)
    assert isinstance(rejected, RejectedResult)
    assert rejected.status == "rejected"
    assert (rejected.state_before, rejected.state_after) == ("registration", "registration")

    invalid = engine.act(user_id="manager", object_id=ORDER_ID, action_id="")
    assert isinstance(invalid, ErrorResult)
    assert invalid.status == "error"
    assert (invalid.state_before, invalid.state_after) == ("registration", "registration")

    action_result = engine.act(user_id="manager", object_id=ORDER_ID, action_id="finish")

    assert action_result == AcceptedResult(
        operation="action",
        user_id="manager",
        object_id=ORDER_ID,
        action_id="finish",
        state_before="registration",
        state_after="composition",
    )
    assert engine.instances[ORDER_ID].state.id == "composition"


def test_process_service_executes_commands_against_their_receiver(workflow, audit):
    engine = make_engine(workflow)
    service = ProcessService(logger=audit)
    start = StartProcessCommand(receiver=engine, user_id="manager", object_id=ORDER_ID)
    finish = RunActionCommand(receiver=engine, user_id="manager", object_id=ORDER_ID, action_id="finish")

    with pytest.raises(RuntimeError, match="Команда для выполнения не установлена"):
        service.execute_command()

    service.set_command(start)
    start_entry = service.execute_command()

    service.set_command(finish)
    finish_entry = service.execute_command()

    assert audit.entries == [start_entry, finish_entry]
    assert start_entry.result == finish_entry.result == "accepted"
    assert (start_entry.state_before, start_entry.state_after) == (None, "registration")
    assert (finish_entry.state_before, finish_entry.state_after) == ("registration", "composition")
    assert engine.instances[ORDER_ID].last_action == "finish"


def test_main_route_to_final_state_and_one_entry_per_command(workflow, audit):
    engine = make_engine(workflow)
    assert_entry(audit, start_command(engine, "manager"), "accepted", None, "registration")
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
        assert_entry(audit, action_command(engine, user, action), "accepted", before, after)
        assert engine.instances[ORDER_ID].last_action == action

    assert len({entry.id for entry in audit.entries}) == 8
    assert_entry(
        audit, action_command(engine, "reviewer", "finish"),
        "rejected", "done", "done", reason="завершён",
    )
    assert_entry(
        audit, start_command(engine, "manager"),
        "rejected", "done", "done", reason="уже запущен",
    )


def test_return_to_composition(workflow, audit):
    engine = make_engine(workflow)
    enter_composition(engine, audit)
    execute_command(audit, action_command(engine, "reviewer", "agree"))

    assert_entry(
        audit, action_command(engine, "reviewer", "correct"),
        "accepted", "price", "composition",
    )


@pytest.mark.parametrize(
    ("make_command", "result", "reason"),
    [
        (partial(start_command, user_id="reviewer"), "rejected", "Требуется"),
        (partial(start_command, user_id="unknown"), "rejected", "пользователь"),
        (partial(start_command, user_id="manager", object_id=ObjectId("unknown")), "rejected", "объект"),
        (partial(action_command, user_id="manager", action_id="finish"), "rejected", "не запущен"),
        (partial(action_command, user_id="manager", action_id=""), "error", "действия"),
        (partial(start_command, user_id=""), "error", "идентификатор пользователя"),
        (partial(start_command, user_id="manager", object_id=ObjectId("")), "error", "идентификатор объекта"),
    ],
)
def test_failed_commands_before_start(workflow, audit, make_command, result, reason):
    engine = make_engine(workflow)

    assert_entry(audit, make_command(engine), result, None, None, reason=reason)
    assert not engine.instances


@pytest.mark.parametrize(
    ("make_command", "reason"),
    [
        (partial(start_command, user_id="manager"), "уже запущен"),
        (partial(action_command, user_id="manager", action_id="agree"), "Требуется"),
        (partial(action_command, user_id="reviewer", action_id="unknown"), "недоступно"),
        (partial(action_command, user_id="reviewer", action_id="correct"), "недоступно"),
    ],
)
def test_rejection_preserves_state_and_last_action(workflow, audit, make_command, reason):
    engine = make_engine(workflow)
    enter_composition(engine, audit)

    assert_entry(audit, make_command(engine), "rejected", "composition", "composition", reason=reason)
    assert engine.instances[ORDER_ID].last_action == "finish"


def test_template_is_selected_by_exact_class(workflow, audit):
    obj, template = workflow
    parent_template = replace(template, target_class=obj.type.parent)
    engine = make_engine((obj, parent_template))

    assert_entry(
        audit, start_command(engine, "manager"),
        "rejected", None, None, reason="отсутствует шаблон",
    )


@pytest.mark.parametrize(("hold", "expected", "after"), [(1, "rejected", "composition"), (None, "accepted", "price")])
def test_inherited_range_and_negated_alternative(workflow, audit, hold, expected, after):
    obj, template = workflow
    values = dict(obj.value)
    values["amount"] = Value(DECIMAL, Decimal("50"))
    values["hold"] = Value(INTEGER, hold) if hold is not None else None
    engine = make_engine((CustomValue(obj.id, obj.type, values), template))
    enter_composition(engine, audit)

    assert_entry(
        audit, action_command(engine, "reviewer", "agree"),
        expected, "composition", after,
        reason="Условия перехода" if hold is not None else None,
    )


def test_ambiguous_transition_preserves_state_and_last_action(workflow, audit):
    obj, template = workflow
    duplicate = replace(template.transitions[1], to_state=template.states["delivery"], condition=Always())
    engine = make_engine((obj, replace(template, transitions=(*template.transitions, duplicate))))
    enter_composition(engine, audit)

    assert_entry(
        audit, action_command(engine, "reviewer", "agree"),
        "error", "composition", "composition", reason="Неоднозначный",
    )
    assert engine.instances[ORDER_ID].last_action == "finish"


def test_invalid_predicate_is_logged_as_error(workflow, audit):
    obj, template = workflow
    invalid = CollectionPredicate("amount", ParameterPredicate("quantity", Filled()), all)
    transition = replace(template.transitions[1], condition=invalid)
    engine = make_engine((obj, replace(template, transitions=(*template.transitions, transition))))
    enter_composition(engine, audit)

    assert_entry(
        audit, action_command(engine, "reviewer", "agree"),
        "error", "composition", "composition", reason="должен быть списком объектов",
    )
    assert engine.instances[ORDER_ID].last_action == "finish"


def test_process_instances_are_independent(workflow, audit):
    obj, template = workflow
    other = CustomValue(ObjectId("order-2"), obj.type, obj.value)
    engine = ProcessEngine(
        objects={obj.id: obj, other.id: other},
        users=USERS,
        templates={obj.type.id: template},
        evaluator=ConditionEvaluator(),
    )

    enter_composition(engine, audit)
    assert_entry(audit, start_command(engine, "manager", other.id), "accepted", None, "registration")
    assert engine.instances[ORDER_ID].state.id == "composition"
    assert engine.instances[other.id].last_action is None
