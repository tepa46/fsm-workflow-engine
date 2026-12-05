import operator
from decimal import Decimal
from math import isqrt

import pytest

from fsm_workflow_engine.domain.conditions import (
    Always,
    And,
    ClassPredicate,
    CollectionPredicate,
    Comparison,
    Filled,
    Not,
    Or,
    ParameterPredicate,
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
)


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
    ("parameter_id", "check", "expected"),
    [
        ("amount", Comparison(operator.eq, 0.1), True),
        ("amount", Comparison(operator.ne, "0.1"), False),
        ("amount", Comparison(operator.lt, 1), True),
        ("amount", Comparison(operator.le, 0.1), True),
        ("amount", Comparison(operator.gt, 1), False),
        ("amount", Comparison(operator.ge, 0.1), True),
        ("amount", SatisfiesConstraints(), True),
        ("note", Comparison(operator.ne, "по умолчанию"), False),
        ("unknown", Comparison(operator.ne, 5), False),
        ("code", Filled(), True),
        ("discount", Filled(), True),
        ("discount", SatisfiesConstraints(), True),
        ("items", Filled(), True),
        ("items", Comparison(operator.eq, 2), True),
        ("items", Comparison(operator.ge, 3), False),
        ("items", SatisfiesConstraints(), True),
        ("main_item", Filled(), True),
        ("main_item", Comparison(operator.eq, "bulk-1"), True),
        ("main_item", Comparison(operator.ne, "regular-1"), True),
    ],
)
def test_parameter_predicates(order_data, parameter_id, check, expected):
    obj, _ = order_data
    assert ParameterPredicate(parameter_id, check).evaluate(obj) is expected


def test_single_reference_and_its_ground_parameter(order_data):
    obj, _ = order_data
    target = obj.value["main_item"]

    assert ParameterPredicate("main_item", Comparison(operator.eq, target)).evaluate(obj)
    assert ReferencePredicate("main_item", ParameterPredicate("quantity", Comparison(operator.eq, 5))).evaluate(obj)
    assert not ReferencePredicate("main_item", ParameterPredicate("quantity", SatisfiesConstraints())).evaluate(obj)


def test_class_predicate_accepts_subclass(order_data):
    obj, base_item = order_data
    predicate = ClassPredicate(base_item)

    assert predicate.evaluate(obj.value["main_item"])
    assert not predicate.evaluate(obj)


@pytest.mark.parametrize(("aggregate", "mixed", "empty"), [(all, False, True), (any, True, False)])
def test_composition_uses_actual_item_class_and_aggregate(order_data, aggregate, mixed, empty):
    obj, _ = order_data
    empty_order = CustomValue(ObjectId("empty"), obj.type)
    predicate = CollectionPredicate("items", ParameterPredicate("quantity", SatisfiesConstraints()), aggregate)

    assert predicate.evaluate(obj) is mixed
    assert predicate.evaluate(empty_order) is empty
    assert not ParameterPredicate("items", Filled()).evaluate(empty_order)
    assert not ParameterPredicate("items", SatisfiesConstraints()).evaluate(empty_order)
    assert not ReferencePredicate("main_item", ParameterPredicate("quantity", Filled())).evaluate(empty_order)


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
    predicate = ParameterPredicate("quantity", SatisfiesConstraints())

    assert predicate.evaluate(valid)
    assert not predicate.evaluate(invalid)


def test_dnf_combines_groups_negates_and_short_circuits(order_data):
    obj, _ = order_data
    amount = ParameterPredicate("amount", SatisfiesConstraints())
    code = ParameterPredicate("code", Filled())
    unset = ParameterPredicate("note", Filled())
    invalid = CollectionPredicate("amount", code, all)

    assert Always().evaluate(obj)
    assert Or(And(unset, invalid), And(amount, code, Not(unset)), invalid).evaluate(obj)
    assert not Or(And(amount, unset), And(code, unset)).evaluate(obj)
