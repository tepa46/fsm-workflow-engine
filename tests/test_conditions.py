from decimal import Decimal

import pytest

from fsm_workflow_engine.engine import ConditionEvaluator
from fsm_workflow_engine.models import (
    DECIMAL,
    INTEGER,
    STRING,
    CustomType,
    CustomValue,
    ListType,
    Literal,
    Max,
    Min,
    MinQuantity,
    ObjectId,
    Parameter,
    Predicate,
    Value,
)


def parameter(path, operator, value=None, *, aggregate=None):
    return Predicate(path, "param", path=path, operator=operator, value=value, aggregate=aggregate)


def evaluate(obj, predicate):
    return ConditionEvaluator().evaluate(((Literal(predicate),),), obj)


@pytest.fixture
def order_data():
    base_item = CustomType(
        "item", "Позиция", [Parameter("quantity", "Количество", INTEGER, constraints=(Min(1),))]
    )
    bulk_item = CustomType(
        "bulk",
        "Оптовая позиция",
        [Parameter("quantity", "Количество", INTEGER, constraints=(Min(10),))],
        parent=base_item,
    )
    items = ListType(base_item)
    order = CustomType(
        "order",
        "Заказ",
        [
            Parameter("amount", "Сумма", DECIMAL, constraints=(Min(0), Max(1))),
            Parameter("note", "Комментарий", STRING, default=Value(STRING, "по умолчанию")),
            Parameter("code", "Код", STRING),
            Parameter("discount", "Скидка", INTEGER),
            Parameter("items", "Позиции", items, constraints=(MinQuantity(2),)),
            Parameter("main_item", "Основная позиция", base_item),
        ],
    )
    regular = CustomValue(ObjectId("regular-1"), base_item, {"quantity": Value(INTEGER, 5)})
    bulk = CustomValue(ObjectId("bulk-1"), bulk_item, {"quantity": Value(INTEGER, 5)})
    obj = CustomValue(
        ObjectId("order-1"),
        order,
        {
            "amount": Value(DECIMAL, Decimal("0.1")),
            "note": None,
            "code": Value(STRING, ""),
            "discount": Value(INTEGER, 0),
            "items": Value(items, (regular, bulk)),
            "main_item": bulk,
        },
    )
    return obj, base_item


@pytest.mark.parametrize(
    ("path", "operator", "value", "expected"),
    [
        ("amount", "=", 0.1, True),
        ("amount", "!=", "0.1", False),
        ("amount", "<", 1, True),
        ("amount", "<=", 0.1, True),
        ("amount", ">", 1, False),
        ("amount", ">=", 0.1, True),
        ("amount", "in_range", None, True),
        ("note", "!=", "по умолчанию", False),
        ("unknown", "!=", 5, False),
        ("code", "filled", None, True),
        ("discount", "filled", None, True),
        ("discount", "in_range", None, True),
        ("items", "filled", None, True),
        ("items", "=", 2, True),
        ("items", ">=", 3, False),
        ("items", "in_range", None, True),
        ("main_item", "=", "bulk-1", True),
        ("main_item", "!=", "regular-1", True),
        ("main_item.quantity", "in_range", None, False),
    ],
)
def test_parameter_predicates(order_data, path, operator, value, expected):
    obj, _ = order_data
    assert evaluate(obj, parameter(path, operator, value)) is expected


def test_class_predicate_accepts_subclass(order_data):
    obj, base_item = order_data
    bulk = obj.value["main_item"]

    assert evaluate(bulk, Predicate("is_item", "class", target_class=base_item))
    assert not evaluate(obj, Predicate("is_item", "class", target_class=base_item))


@pytest.mark.parametrize(("aggregate", "mixed", "empty"), [("all", False, True), ("any", True, False)])
def test_composition_uses_actual_item_class_and_aggregate(order_data, aggregate, mixed, empty):
    obj, _ = order_data
    empty_order = CustomValue(ObjectId("empty"), obj.type)
    predicate = parameter("items.quantity", "in_range", aggregate=aggregate)

    assert evaluate(obj, predicate) is mixed
    assert evaluate(empty_order, predicate) is empty
    assert not evaluate(empty_order, parameter("items", "filled"))
    assert not evaluate(empty_order, parameter("items", "in_range"))
    assert not evaluate(empty_order, parameter("main_item.quantity", "filled"))


def test_aggregate_can_be_registered(order_data):
    obj, _ = order_data
    predicate = parameter("items.quantity", "in_range", aggregate="exactly_one")
    evaluator = ConditionEvaluator({"exactly_one": lambda results: sum(results) == 1})

    assert evaluator.evaluate(((Literal(predicate),),), obj)


@pytest.mark.parametrize(
    ("path", "aggregate", "message"),
    [
        ("items.quantity", "unknown", "Неизвестный агрегатор"),
        ("items.quantity", None, "требуется агрегатор"),
        ("main_item.quantity", "any", "агрегатор недопустим"),
        ("items.main.quantity", "all", "Некорректный путь"),
    ],
)
def test_invalid_path_or_aggregate_reports_error(order_data, path, aggregate, message):
    obj, _ = order_data
    with pytest.raises(ValueError, match=message):
        evaluate(obj, parameter(path, "filled", aggregate=aggregate))


def test_dnf_combines_groups_negates_and_short_circuits(order_data):
    obj, _ = order_data
    amount = Literal(parameter("amount", "in_range"))
    code = Literal(parameter("code", "filled"))
    unset = Literal(parameter("note", "filled"))
    not_unset = Literal(unset.predicate, negated=True)
    invalid = Literal(parameter("items.quantity", "in_range", aggregate="invalid"))
    evaluator = ConditionEvaluator()

    assert evaluator.evaluate((), obj)
    assert evaluator.evaluate(((unset, invalid), (amount, code, not_unset), (invalid,)), obj)
    assert not evaluator.evaluate(((amount, unset), (code, unset)), obj)
