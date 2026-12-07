from concurrent.futures import ThreadPoolExecutor
from dataclasses import FrozenInstanceError, replace
from decimal import Decimal
from functools import partial

import pytest

from fsm_workflow_engine.audit import MemoryLog
from fsm_workflow_engine.domain.conditions import (
    Always,
    And,
    CollectionPredicate,
    Comparison,
    ComparisonPredicate,
    FilledPredicate,
    Not,
    Or,
    SatisfiesConstraints,
)
from fsm_workflow_engine.domain.objects import (
    CustomType,
    CustomValue,
    DECIMAL,
    GroundValue,
    INTEGER,
    ListType,
    ListValue,
    Max,
    Min,
    ObjectId,
    Parameter,
)
from fsm_workflow_engine.domain.processes import Action, ProcessTemplate, State, Transition, User
from fsm_workflow_engine.engine import (
    CanStartCommand,
    CanStartResult,
    ListActionsCommand,
    ListActionsResult,
    ListInstancesCommand,
    ListInstancesResult,
    ProcessService,
    RunActionCommand,
    StartProcessCommand,
)
from fsm_workflow_engine.engine._runtime import ProcessEngine
from fsm_workflow_engine.engine.results import AcceptedResult, ErrorResult, RejectedResult
from fsm_workflow_engine.evaluation import DEFAULT_CONDITION_CONFIG, ConditionEvaluator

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
        [
            Parameter(
                "quantity",
                "Количество",
                INTEGER,
                default=GroundValue(1, ground_type=INTEGER),
                constraints=(Min(1),),
            ),
        ],
    )
    items_type = ListType(item)
    order = CustomType(
        "supply_order",
        "Заказ на поставку",
        [
            Parameter("amount", "Сумма заказа", DECIMAL, constraints=(Min(100), Max(500))),
            Parameter("items", "Позиции", items_type),
            Parameter("urgent", "Срочный", INTEGER, default=GroundValue(1, ground_type=INTEGER)),
            Parameter("hold", "Приостановлен", INTEGER),
        ],
        parent=base,
    )
    item_obj = CustomValue(ObjectId("item-1"), item)
    obj = CustomValue(
        ORDER_ID, order,
        {
            "amount": GroundValue(Decimal("200"), ground_type=DECIMAL),
            "items": ListValue((item_obj,), element_type=item),
        },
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
        "valid_amount": SatisfiesConstraints("amount"),
        "item_quantities_valid": CollectionPredicate("items", SatisfiesConstraints("quantity"), all),
        "urgent": ComparisonPredicate(
            "urgent", Comparison(DEFAULT_CONDITION_CONFIG.operators["="], GroundValue(1, ground_type=INTEGER)),
        ),
        "hold": FilledPredicate("hold"),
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


def make_service(workflow, audit):
    obj, template = workflow
    return ProcessService(
        objects={obj.id: obj},
        users=USERS,
        templates={template.target_class.id: template},
        evaluator=ConditionEvaluator(),
        logger=audit,
    )


def start(user_id, object_id=ORDER_ID):
    return StartProcessCommand(user_id=user_id, object_id=object_id)


def action(user_id, action_id):
    return RunActionCommand(user_id=user_id, object_id=ORDER_ID, action_id=action_id)


def assert_entry(service, audit, command, status, before, after, *, reason=None):
    count = len(audit.entries)
    entry = service.execute(command)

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
    instance = service.execute(ListInstancesCommand()).instances.get(command.object_id)
    assert (instance.state.id if instance else None) == after
    if reason is None:
        assert entry.reason is None
    else:
        assert reason in entry.reason
    return entry


def enter_composition(service):
    assert service.execute(start("manager")).result == "accepted"
    assert service.execute(action("manager", "finish")).result == "accepted"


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
    assert rejected.reason == "Процесс уже запущен"
    assert not hasattr(rejected, "events")
    assert (rejected.state_before, rejected.state_after) == ("registration", "registration")

    invalid = engine.act(user_id="manager", object_id=ORDER_ID, action_id="")
    assert isinstance(invalid, ErrorResult)
    assert invalid.status == "error"
    assert invalid.reason
    assert not hasattr(invalid, "events")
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


def test_service_passes_its_receiver_to_the_command(workflow, audit):
    first_service = make_service(workflow, audit)
    second_audit = MemoryLog()
    second_service = make_service(workflow, second_audit)
    command = start("manager")
    finish = action("manager", "finish")

    first_entry = first_service.execute(command)
    finish_entry = first_service.execute(finish)
    second_entry = second_service.execute(command)

    assert audit.entries == [first_entry, finish_entry]
    assert second_audit.entries == [second_entry]
    assert first_entry.result == second_entry.result == finish_entry.result == "accepted"
    assert finish_entry.state_after == "composition"
    assert first_service.execute(ListInstancesCommand()).instances[ORDER_ID].last_action == "finish"
    assert second_service.execute(ListInstancesCommand()).instances[ORDER_ID].state.id == "registration"


def test_main_route_to_final_state_and_one_entry_per_command(workflow, audit):
    service = make_service(workflow, audit)
    assert_entry(service, audit, start("manager"), "accepted", None, "registration")
    assert service.execute(ListInstancesCommand()).instances[ORDER_ID].last_action is None

    for before, user, action_id, after in (
        ("registration", "manager", "finish", "composition"),
        ("composition", "reviewer", "agree", "price"),
        ("price", "reviewer", "agree", "delivery"),
        ("delivery", "reviewer", "agree", "payment"),
        ("payment", "reviewer", "agree", "decision"),
        ("decision", "reviewer", "execute", "execution"),
        ("execution", "reviewer", "finish", "done"),
    ):
        assert_entry(service, audit, action(user, action_id), "accepted", before, after)
        assert service.execute(ListInstancesCommand()).instances[ORDER_ID].last_action == action_id

    assert len({entry.id for entry in audit.entries}) == 8
    reviewer_preview = service.execute(ListActionsCommand(user_id="reviewer", object_id=ORDER_ID))
    manager_preview = service.execute(ListActionsCommand(user_id="manager", object_id=ORDER_ID))
    assert all(item.allowed_by_role and not item.executable for item in reviewer_preview.actions)
    assert all(not item.allowed_by_role and not item.executable for item in manager_preview.actions)
    assert all(item.reason == "Процесс завершён" for item in reviewer_preview.actions)
    assert len(audit.entries) == 8

    assert_entry(
        service, audit, action("reviewer", "finish"),
        "rejected", "done", "done", reason="завершён",
    )
    assert_entry(
        service, audit, start("manager"),
        "rejected", "done", "done", reason="уже запущен",
    )


def test_return_to_composition(workflow, audit):
    service = make_service(workflow, audit)
    enter_composition(service)
    service.execute(action("reviewer", "agree"))

    assert_entry(
        service, audit, action("reviewer", "correct"),
        "accepted", "price", "composition",
    )


@pytest.mark.parametrize(
    ("make_command", "result", "reason"),
    [
        (partial(start, user_id="reviewer"), "rejected", "Требуется"),
        (partial(start, user_id="unknown"), "rejected", "пользователь"),
        (partial(start, user_id="manager", object_id=ObjectId("unknown")), "rejected", "объект"),
        (partial(action, user_id="manager", action_id="finish"), "rejected", "не запущен"),
        (partial(action, user_id="manager", action_id=""), "error", "действия"),
        (partial(start, user_id=""), "error", "идентификатор пользователя"),
        (partial(start, user_id="manager", object_id=ObjectId("")), "error", "идентификатор объекта"),
    ],
)
def test_failed_commands_before_start(workflow, audit, make_command, result, reason):
    service = make_service(workflow, audit)

    assert_entry(service, audit, make_command(), result, None, None, reason=reason)
    assert not service.execute(ListInstancesCommand()).instances


@pytest.mark.parametrize(
    ("make_command", "reason"),
    [
        (partial(start, user_id="manager"), "уже запущен"),
        (partial(action, user_id="manager", action_id="agree"), "Требуется"),
        (partial(action, user_id="reviewer", action_id="unknown"), "недоступно"),
        (partial(action, user_id="reviewer", action_id="correct"), "недоступно"),
    ],
)
def test_rejection_preserves_state_and_last_action(workflow, audit, make_command, reason):
    service = make_service(workflow, audit)
    enter_composition(service)

    assert_entry(service, audit, make_command(), "rejected", "composition", "composition", reason=reason)
    assert service.execute(ListInstancesCommand()).instances[ORDER_ID].last_action == "finish"


def test_template_is_selected_by_exact_class(workflow, audit):
    obj, template = workflow
    parent_template = replace(template, target_class=obj.type.parent)
    service = make_service((obj, parent_template), audit)

    assert_entry(
        service, audit, start("manager"),
        "rejected", None, None, reason="отсутствует шаблон",
    )


@pytest.mark.parametrize(("hold", "expected", "after"), [(1, "rejected", "composition"), (None, "accepted", "price")])
def test_inherited_range_and_negated_alternative(workflow, audit, hold, expected, after):
    obj, template = workflow
    values = dict(obj.value)
    values["amount"] = GroundValue(Decimal("50"), ground_type=DECIMAL)
    values["hold"] = GroundValue(hold, ground_type=INTEGER) if hold is not None else None
    service = make_service((CustomValue(obj.id, obj.type, values), template), audit)
    enter_composition(service)

    assert_entry(
        service, audit, action("reviewer", "agree"),
        expected, "composition", after,
        reason="Условия перехода" if hold is not None else None,
    )


def test_ambiguous_transition_preserves_state_and_last_action(workflow, audit):
    obj, template = workflow
    duplicate = replace(template.transitions[1], to_state=template.states["delivery"], condition=Always())
    service = make_service((obj, replace(template, transitions=(*template.transitions, duplicate))), audit)
    enter_composition(service)

    result = service.execute(ListActionsCommand(user_id="reviewer", object_id=obj.id))
    assert isinstance(result, ListActionsResult)
    preview = next(item for item in result.actions if item.action.id == "agree")
    assert not preview.executable
    assert preview.target_states == ("price", "delivery")
    assert len(audit.entries) == 2

    entry = assert_entry(
        service, audit, action("reviewer", "agree"),
        "error", "composition", "composition", reason="Неоднозначный",
    )
    assert preview.reason == entry.reason
    assert service.execute(ListInstancesCommand()).instances[ORDER_ID].last_action == "finish"


def test_invalid_predicate_is_logged_as_error(workflow, audit):
    obj, template = workflow
    invalid = CollectionPredicate("amount", FilledPredicate("quantity"), all)
    transition = replace(template.transitions[1], condition=invalid)
    service = make_service((obj, replace(template, transitions=(*template.transitions, transition))), audit)
    enter_composition(service)

    result = service.execute(ListActionsCommand(user_id="reviewer", object_id=obj.id))
    assert isinstance(result, ListActionsResult)
    preview = next(item for item in result.actions if item.action.id == "agree")
    assert not preview.executable
    assert len(audit.entries) == 2

    entry = assert_entry(
        service, audit, action("reviewer", "agree"),
        "error", "composition", "composition", reason="должен быть списком объектов",
    )
    assert preview.reason == entry.reason
    assert service.execute(ListInstancesCommand()).instances[ORDER_ID].last_action == "finish"


def test_process_instances_are_independent(workflow, audit):
    obj, template = workflow
    other = CustomValue(ObjectId("order-2"), obj.type, obj.value)
    service = ProcessService(
        objects={obj.id: obj, other.id: other},
        users=USERS,
        templates={obj.type.id: template},
        evaluator=ConditionEvaluator(),
        logger=audit,
    )

    enter_composition(service)
    assert_entry(service, audit, start("manager", other.id), "accepted", None, "registration")
    assert service.execute(ListInstancesCommand()).instances[ORDER_ID].state.id == "composition"
    assert service.execute(ListInstancesCommand()).instances[other.id].last_action is None


def test_preview_rejects_start_without_allowed_roles(workflow, audit):
    obj, template = workflow
    service = make_service((obj, replace(template, create_roles=frozenset())), audit)
    query = CanStartCommand(user_id="manager", object_id=obj.id)

    result = service.execute(query)

    assert result == CanStartResult(allowed=False, reason="Нет разрешённых ролей")
    assert not service.execute(ListInstancesCommand()).instances
    assert not audit.entries
    assert service.execute(start("manager")).reason == result.reason


def test_service_serializes_commands_and_exposes_immutable_instances(workflow, audit):
    service = make_service(workflow, audit)
    command = start("manager")
    before = service.execute(ListInstancesCommand())
    assert isinstance(before, ListInstancesResult)

    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(service.execute, command) for _ in range(2)]
        results = [future.result() for future in futures]

    assert sorted(result.result for result in results) == ["accepted", "rejected"]
    assert [entry.result for entry in audit.entries] == ["accepted", "rejected"]
    assert not before.instances

    instance = service.execute(ListInstancesCommand()).instances[ORDER_ID]
    with pytest.raises(FrozenInstanceError):
        instance.state = instance.template.states["done"]
