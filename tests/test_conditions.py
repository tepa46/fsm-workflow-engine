from decimal import Decimal
from math import isqrt

import pytest

from fsm_workflow_engine.domain.conditions import (
    Always,
    And,
    ClassPredicate,
    CollectionPredicate,
    Comparison,
    ComparisonPredicate,
    FilledPredicate,
    Not,
    Or,
    ReferencePredicate,
    SatisfiesConstraints,
)
from fsm_workflow_engine.domain.objects import (
    Constraint,
    CustomType,
    CustomValue,
    DECIMAL,
    GroundValue,
    INTEGER,
    ListType,
    ListValue,
    Max,
    Min,
    MinQuantity,
    ObjectId,
    Parameter,
    STRING,
    Value,
)
from fsm_workflow_engine.evaluation import DEFAULT_CONDITION_CONFIG


def comparison(symbol: str, operand: Value) -> Comparison:
    return Comparison(DEFAULT_CONDITION_CONFIG.operators[symbol], operand)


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
            Parameter("note", "Комментарий", STRING, default=GroundValue("по умолчанию", ground_type=STRING)),
            Parameter("code", "Код", STRING),
            Parameter("discount", "Скидка", INTEGER),
            Parameter("items", "Позиции", items, constraints=(MinQuantity(2),)),
            Parameter("main_item", "Основная позиция", base_item),
        ],
    )
    regular = CustomValue(ObjectId("regular-1"), base_item, {"quantity": GroundValue(5, ground_type=INTEGER)})
    bulk = CustomValue(ObjectId("bulk-1"), bulk_item, {"quantity": GroundValue(5, ground_type=INTEGER)})
    obj = CustomValue(
        ObjectId("order-1"),
        order,
        {
            "amount": GroundValue(Decimal("0.1"), ground_type=DECIMAL),
            "note": None,
            "code": GroundValue("", ground_type=STRING),
            "discount": GroundValue(0, ground_type=INTEGER),
            "items": ListValue((regular, bulk), element_type=base_item),
            "main_item": bulk,
        },
    )
    return obj, base_item


@pytest.mark.parametrize(
    ("predicate", "expected"),
    [
        (ComparisonPredicate("amount", comparison("=", GroundValue(Decimal("0.1"), ground_type=DECIMAL))), True),
        (ComparisonPredicate("amount", comparison("!=", GroundValue("0.1", ground_type=STRING))), False),
        (ComparisonPredicate("amount", comparison("<", GroundValue(1, ground_type=INTEGER))), True),
        (ComparisonPredicate("amount", comparison("<=", GroundValue("0.1", ground_type=STRING))), True),
        (ComparisonPredicate("amount", comparison(">", GroundValue(1, ground_type=INTEGER))), False),
        (ComparisonPredicate("amount", comparison(">=", GroundValue("0.1", ground_type=STRING))), True),
        (SatisfiesConstraints("amount"), True),
        (ComparisonPredicate("note", comparison("!=", GroundValue("по умолчанию", ground_type=STRING))), False),
        (ComparisonPredicate("unknown", comparison("!=", GroundValue(5, ground_type=INTEGER))), False),
        (FilledPredicate("code"), True),
        (FilledPredicate("discount"), True),
        (SatisfiesConstraints("discount"), True),
        (FilledPredicate("items"), True),
        (ComparisonPredicate("items", comparison("=", GroundValue(2, ground_type=INTEGER))), True),
        (ComparisonPredicate("items", comparison(">=", GroundValue(3, ground_type=INTEGER))), False),
        (SatisfiesConstraints("items"), True),
        (FilledPredicate("main_item"), True),
        (ComparisonPredicate("main_item", comparison("=", GroundValue("bulk-1", ground_type=STRING))), True),
        (ComparisonPredicate("main_item", comparison("!=", GroundValue("regular-1", ground_type=STRING))), True),
    ],
)
def test_parameter_predicates(order_data, predicate, expected):
    obj, _ = order_data
    assert predicate.evaluate(obj) is expected


def test_single_reference_and_its_ground_parameter(order_data):
    obj, _ = order_data
    target = obj.value["main_item"]
    quantity_comparison = comparison("=", GroundValue(5, ground_type=INTEGER))

    assert ComparisonPredicate("main_item", comparison("=", target)).evaluate(obj)
    assert ReferencePredicate("main_item", ComparisonPredicate("quantity", quantity_comparison)).evaluate(obj)
    assert not ReferencePredicate("main_item", SatisfiesConstraints("quantity")).evaluate(obj)


def test_class_predicate_accepts_subclass(order_data):
    obj, base_item = order_data
    predicate = ClassPredicate(base_item)

    assert predicate.evaluate(obj.value["main_item"])
    assert not predicate.evaluate(obj)


@pytest.mark.parametrize(("aggregate", "mixed", "empty"), [(all, False, True), (any, True, False)])
def test_composition_uses_actual_item_class_and_aggregate(order_data, aggregate, mixed, empty):
    obj, _ = order_data
    empty_order = CustomValue(ObjectId("empty"), obj.type)
    predicate = CollectionPredicate("items", SatisfiesConstraints("quantity"), aggregate)

    assert predicate.evaluate(obj) is mixed
    assert predicate.evaluate(empty_order) is empty
    assert not FilledPredicate("items").evaluate(empty_order)
    assert not SatisfiesConstraints("items").evaluate(empty_order)
    assert not ReferencePredicate("main_item", FilledPredicate("quantity")).evaluate(empty_order)


def test_satisfies_constraints_checks_arbitrary_parameter_rules():
    class SquarePlusOne(Constraint):
        def supports(self, param_type):
            return param_type == INTEGER

        def check(self, value):
            return value >= 1 and isqrt(value - 1) ** 2 == value - 1

    item_type = CustomType(
        "item", "Позиция", [Parameter("quantity", "Количество", INTEGER, constraints=(SquarePlusOne(),))]
    )
    valid = CustomValue(ObjectId("valid"), item_type, {"quantity": GroundValue(5, ground_type=INTEGER)})
    invalid = CustomValue(ObjectId("invalid"), item_type, {"quantity": GroundValue(6, ground_type=INTEGER)})
    predicate = SatisfiesConstraints("quantity")

    assert predicate.evaluate(valid)
    assert not predicate.evaluate(invalid)


def test_dnf_combines_groups_negates_and_short_circuits(order_data):
    obj, _ = order_data
    amount = SatisfiesConstraints("amount")
    code = FilledPredicate("code")
    unset = FilledPredicate("note")
    invalid = CollectionPredicate("amount", code, all)

    assert Always().evaluate(obj)
    assert Or(And(unset, invalid), And(amount, code, Not(unset)), invalid).evaluate(obj)
    assert not Or(And(amount, unset), And(code, unset)).evaluate(obj)
