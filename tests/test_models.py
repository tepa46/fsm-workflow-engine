from dataclasses import FrozenInstanceError
from decimal import Decimal
import pytest

from fsm_workflow_engine.audit import LogEntry
from fsm_workflow_engine.domain.conditions import And, ClassPredicate, SatisfiesConstraints
from fsm_workflow_engine.domain.objects import (
    CustomType,
    CustomValue,
    DECIMAL,
    GroundType,
    GroundValue,
    INTEGER,
    ListType,
    ListValue,
    Max,
    MaxQuantity,
    Min,
    MinQuantity,
    ObjectId,
    Parameter,
    STRING,
    Value,
)
from fsm_workflow_engine.domain.processes import Action, ProcessTemplate, State, Transition, User


# --- 1. Примитивные значения и рантайм-валидация ---


class TestPrimitiveValues:
    @pytest.mark.parametrize("raw", [0, -1, 42, -10**18, 10**30])
    def test_integer_valid(self, raw):
        v = GroundValue(raw, ground_type=INTEGER)
        assert v.type is INTEGER
        assert v.value == raw

    @pytest.mark.parametrize("bad", [True, False, 1.0, Decimal("1"), "1", None, (), []])
    def test_integer_rejects_invalid_and_bool(self, bad):
        with pytest.raises(TypeError):
            GroundValue(bad, ground_type=INTEGER)

    @pytest.mark.parametrize("raw", [Decimal("0"), Decimal("-0.0001"), Decimal("999999.99")])
    def test_decimal_valid(self, raw):
        v = GroundValue(raw, ground_type=DECIMAL)
        assert v.type is DECIMAL
        assert v.value == raw

    @pytest.mark.parametrize("bad", [0, 1, 1.5, True, False, "1.5", None])
    def test_decimal_rejects_non_decimal(self, bad):
        with pytest.raises(TypeError):
            GroundValue(bad, ground_type=DECIMAL)

    @pytest.mark.parametrize(
        "non_finite",
        [Decimal("NaN"), Decimal("-NaN"), Decimal("sNaN"), Decimal("Infinity"), Decimal("-Infinity")],
    )
    def test_decimal_accepts_nan_and_infinity(self, non_finite):
        value = GroundValue(non_finite, ground_type=DECIMAL)

        assert value.value is non_finite

    @pytest.mark.parametrize("raw", ["", " ", "АБВГ.123456.001", "line1\nline2"])
    def test_string_valid_including_empty(self, raw):
        v = GroundValue(raw, ground_type=STRING)
        assert v.type is STRING
        assert v.value == raw

    @pytest.mark.parametrize("bad", [123, None, True, b"bytes", ["a"]])
    def test_string_rejects_non_str(self, bad):
        with pytest.raises(TypeError):
            GroundValue(bad, ground_type=STRING)

    def test_value_is_abstract(self):
        with pytest.raises(TypeError, match="abstract"):
            Value()

    def test_ground_value_requires_explicit_ground_type(self):
        with pytest.raises(TypeError, match="ground_type"):
            GroundValue(42)
        with pytest.raises(TypeError, match="GroundType"):
            GroundValue(42, ground_type=ListType(INTEGER))

    def test_value_is_immutable(self):
        v = GroundValue(10, ground_type=INTEGER)
        with pytest.raises(FrozenInstanceError):
            v.value = 20  # type: ignore[misc]


# --- 2. Списки (ListType), вложенность и ковариантность ---


class TestListValues:
    def test_primitive_list_valid_and_empty(self):
        lt = ListType(INTEGER)
        empty = ListValue((), element_type=INTEGER)
        items = (GroundValue(1, ground_type=INTEGER), GroundValue(2, ground_type=INTEGER))
        filled = ListValue(items, element_type=INTEGER)
        assert empty.type == filled.type == lt
        assert empty.value == ()
        assert len(filled.value) == 2

    def test_list_rejects_mutable_list_unwrapped_and_mixed_elements(self):
        with pytest.raises(TypeError):
            ListValue([GroundValue(1, ground_type=INTEGER)], element_type=INTEGER)  # type: ignore[arg-type]
        with pytest.raises(TypeError):
            ListValue((1, 2), element_type=INTEGER)  # type: ignore[arg-type]
        with pytest.raises(TypeError):
            ListValue((GroundValue(1, ground_type=INTEGER), GroundValue("2", ground_type=STRING)), element_type=INTEGER)

    def test_list_requires_explicit_element_type(self):
        with pytest.raises(TypeError, match="element_type"):
            ListValue(())
        with pytest.raises(TypeError, match="element_type"):
            ListValue((GroundValue(1, ground_type=INTEGER),))

    def test_nested_list_type(self):
        items = (GroundValue(1, ground_type=INTEGER), GroundValue(2, ground_type=INTEGER))
        matrix = ListValue(
            (
                ListValue(items, element_type=INTEGER),
                ListValue((), element_type=INTEGER),
            ),
            element_type=ListType(INTEGER),
        )
        assert matrix.type == ListType(ListType(INTEGER))
        assert len(matrix.value) == 2

    def test_list_covariance_and_contravariance_rejection(self):
        grand = CustomType("grand", "База")
        parent = CustomType("parent", "Средний", parent=grand)
        child = CustomType("child", "Лист", parent=parent)
        unrelated = CustomType("other", "Чужой")

        holder = CustomType("holder", "Контейнер", [Parameter("items", "Элементы", ListType(parent))])

        g_val = CustomValue(ObjectId("g-1"), grand)
        p_val = CustomValue(ObjectId("p-1"), parent)
        c_val = CustomValue(ObjectId("c-1"), child)
        u_val = CustomValue(ObjectId("u-1"), unrelated)

        h1 = CustomValue(ObjectId("h-1"), holder, {"items": ListValue((p_val, c_val), element_type=parent)})
        assert h1.value["items"].value == (p_val, c_val)

        h2 = CustomValue(ObjectId("h-2"), holder, {"items": ListValue((c_val,), element_type=child)})
        h3 = CustomValue(ObjectId("h-3"), holder, {"items": ListValue((), element_type=child)})
        assert h2.value["items"].value == (c_val,)
        assert h3.value["items"].value == ()

        with pytest.raises(TypeError):
            ListValue((g_val,), element_type=parent)
        with pytest.raises(TypeError):
            ListValue((c_val, u_val), element_type=parent)
        with pytest.raises(TypeError):
            CustomValue(ObjectId("h-bad-1"), holder, {"items": ListValue((), element_type=grand)})
        with pytest.raises(TypeError):
            CustomValue(ObjectId("h-bad-2"), holder, {"items": ListValue((c_val,), element_type=grand)})

    def test_list_accepts_siblings_under_declared_ancestor(self):
        animal = CustomType("animal", "Животное")
        dog = CustomValue(ObjectId("dog-1"), CustomType("dog", "Собака", parent=animal))
        cat = CustomValue(ObjectId("cat-1"), CustomType("cat", "Кошка", parent=animal))

        assert ListValue((dog, cat), element_type=animal).type == ListType(animal)


# --- 3. Ограничения (Constraints) ---


class TestConstraints:
    @pytest.mark.parametrize("cls", [Min, Max])
    @pytest.mark.parametrize("bad", [True, False, 1.5, "10", None])
    def test_numeric_bounds_reject_bad_types(self, cls, bad):
        with pytest.raises(TypeError):
            cls(bad)

    @pytest.mark.parametrize("cls", [Min, Max])
    @pytest.mark.parametrize(
        "non_finite",
        [Decimal("NaN"), Decimal("-NaN"), Decimal("sNaN"), Decimal("Infinity"), Decimal("-Infinity")],
    )
    def test_numeric_bounds_reject_non_finite_decimal(self, cls, non_finite):
        with pytest.raises(ValueError):
            cls(non_finite)

    @pytest.mark.parametrize(
        ("constraint", "value", "expected"),
        [
            (Min(10), 9, False),
            (Min(10), 10, True),
            (Min(10), 11, True),
            (Min(10), Decimal("9.9999"), False),
            (Min(10), Decimal("10.00"), True),
            (Min(Decimal("1.5")), 1, False),
            (Min(Decimal("1.5")), 2, True),
            (Min(Decimal("1.5")), Decimal("1.5"), True),
            (Min(-5), -6, False),
            (Min(-5), -5, True),
            (Max(10), 9, True),
            (Max(10), 10, True),
            (Max(10), 11, False),
            (Max(10), Decimal("10.0"), True),
            (Max(10), Decimal("10.0001"), False),
            (Max(Decimal("1.5")), 1, True),
            (Max(Decimal("1.5")), 2, False),
            (Max(Decimal("-2.5")), Decimal("-2.5"), True),
            (Max(Decimal("-2.5")), Decimal("-2.4"), False),
        ],
    )
    def test_min_max_inclusive_and_mixed_int_decimal(self, constraint, value, expected):
        assert constraint.check(value) is expected

    @pytest.mark.parametrize("cls", [MinQuantity, MaxQuantity])
    @pytest.mark.parametrize("bad", [-1, -100, True, False, 1.0, Decimal("1"), "1", None])
    def test_quantity_bounds_reject_invalid(self, cls, bad):
        with pytest.raises(ValueError):
            cls(bad)

    @pytest.mark.parametrize(
        ("constraint", "items", "expected"),
        [
            (MinQuantity(0), (), True),
            (MinQuantity(2), (), False),
            (MinQuantity(2), (1,), False),
            (MinQuantity(2), (1, 2), True),
            (MinQuantity(2), (1, 2, 3), True),
            (MaxQuantity(0), (), True),
            (MaxQuantity(0), (1,), False),
            (MaxQuantity(2), (), True),
            (MaxQuantity(2), (1, 2), True),
            (MaxQuantity(2), (1, 2, 3), False),
        ],
    )
    def test_quantity_boundaries(self, constraint, items, expected):
        assert constraint.check(items) is expected

    def test_supports_matrix(self):
        custom = CustomType("c", "Класс")
        lst = ListType(custom)

        for num_c in (Min(0), Max(10)):
            assert num_c.supports(INTEGER) is True
            assert num_c.supports(DECIMAL) is True
            assert num_c.supports(STRING) is False
            assert num_c.supports(lst) is False
            assert num_c.supports(custom) is False

        for qty_c in (MinQuantity(1), MaxQuantity(5)):
            assert qty_c.supports(lst) is True
            assert qty_c.supports(ListType(INTEGER)) is True
            assert qty_c.supports(INTEGER) is False
            assert qty_c.supports(DECIMAL) is False
            assert qty_c.supports(STRING) is False
            assert qty_c.supports(custom) is False


# --- 4. Параметры ---


class TestParameters:
    def test_constraints_copied_to_immutable_tuple(self):
        raw_constraints = [Min(1), Max(10)]
        p = Parameter("sheets", "Листы", INTEGER, constraints=raw_constraints)  # type: ignore[arg-type]
        raw_constraints.clear()
        assert p.constraints == (Min(1), Max(10))

    @pytest.mark.parametrize(
        ("param_type", "constraint"),
        [
            (STRING, Min(1)),
            (STRING, Max(10)),
            (STRING, MinQuantity(1)),
            (INTEGER, MinQuantity(1)),
            (DECIMAL, MaxQuantity(5)),
            (ListType(INTEGER), Min(1)),
            (ListType(INTEGER), Max(10)),
        ],
    )
    def test_incompatible_constraint_rejected(self, param_type, constraint):
        with pytest.raises(TypeError):
            Parameter("p", "Параметр", param_type, constraints=(constraint,))

    @pytest.mark.parametrize(
        ("value", "constraints"),
        [
            (GroundValue(10, ground_type=INTEGER), (Min(10), Max(5))),
            (GroundValue(Decimal("2.4"), ground_type=DECIMAL), (Min(Decimal("2.5")), Max(Decimal("2.4")))),
            (GroundValue(5, ground_type=INTEGER), (Min(1), Min(10), Max(5))),
            (ListValue((GroundValue(1, ground_type=INTEGER),), element_type=INTEGER), (MinQuantity(3), MaxQuantity(1))),
        ],
    )
    def test_contradictory_bounds_fail_at_evaluation(self, value, constraints):
        parameter = Parameter("p", "Параметр", value.type, constraints=constraints)
        item_type = CustomType("item", "Объект", [parameter])
        obj = CustomValue(ObjectId("item-1"), item_type, {"p": value})

        assert not SatisfiesConstraints("p").evaluate(obj)

    def test_incompatible_defaults_rejected(self):
        base = CustomType("base", "База")
        sub = CustomType("sub", "Подкласс", parent=base)
        base_obj = CustomValue(ObjectId("b-1"), base)

        with pytest.raises(TypeError):
            Parameter("i", "Int", INTEGER, default=GroundValue(Decimal("1"), ground_type=DECIMAL))  # type: ignore[arg-type]
        with pytest.raises(TypeError):
            Parameter("d", "Dec", DECIMAL, default=GroundValue(1, ground_type=INTEGER))  # type: ignore[arg-type]
        with pytest.raises(TypeError):
            Parameter("ref", "Ref", sub, default=base_obj)
        with pytest.raises(TypeError):
            Parameter("lst", "Lst", ListType(sub), default=ListValue((), element_type=base))

    def test_subtype_default_allowed(self):
        base = CustomType("base", "База")
        sub = CustomType("sub", "Подкласс", parent=base)
        sub_obj = CustomValue(ObjectId("s-1"), sub)

        p = Parameter("ref", "Ссылка", base, default=sub_obj)
        assert p.default == sub_obj

    def test_default_out_of_range_is_allowed_at_load_time(self):
        p = Parameter(
            "sheets",
            "Листы",
            INTEGER,
            default=GroundValue(999, ground_type=INTEGER),
            constraints=(Min(1), Max(20)),
        )
        assert p.default == GroundValue(999, ground_type=INTEGER)


# --- 5. Пользовательские типы и наследование ---


class TestCustomTypeInheritance:
    def test_type_equality_and_hashing(self):
        t1_a = CustomType("order", "Заказ")
        t1_b = CustomType("order", "Заказ (копия)")
        t2 = CustomType("company", "Компания")

        assert t1_a == t1_b
        assert hash(t1_a) == hash(t1_b)
        assert t1_a != t2
        assert INTEGER != STRING
        assert ListType(INTEGER) == ListType(INTEGER)
        assert ListType(INTEGER) != ListType(STRING)

    def test_equivalent_ground_type_validates_its_value(self):
        integer = GroundType("integer", "Количество")
        assert integer == INTEGER
        assert integer.raw_type() is int
        assert DECIMAL.raw_type() is Decimal
        assert STRING.raw_type() is str
        assert GroundValue(42, ground_type=integer) == GroundValue(42, ground_type=INTEGER)
        with pytest.raises(TypeError):
            GroundValue("42", ground_type=integer)

    def test_list_type_identity_follows_element_type(self):
        item = CustomType("item", "Позиция")
        renamed = CustomType("item", "Товар")
        assert ListType(item) == ListType(renamed)
        assert hash(ListType(item)) == hash(ListType(renamed))

        same_id = CustomType("integer", "Объект")
        assert not same_id.is_a(INTEGER)
        assert not ListType(same_id).is_a(ListType(INTEGER))

    def test_multilevel_inheritance_and_is_a(self):
        root = CustomType("root", "Корень", [Parameter("a", "A", INTEGER)])
        mid = CustomType("mid", "Середина", [Parameter("b", "B", STRING)], parent=root)
        leaf = CustomType("leaf", "Лист", [Parameter("c", "C", DECIMAL)], parent=mid)
        sibling = CustomType("sibling", "Сосед", parent=root)

        assert leaf.is_a(leaf)
        assert leaf.is_a(mid)
        assert leaf.is_a(root)
        assert not leaf.is_a(sibling)
        assert not root.is_a(leaf)
        assert not mid.is_a(leaf)
        assert set(leaf.parameters.keys()) == {"a", "b", "c"}
        assert set(leaf.declared_parameters.keys()) == {"c"}

    @pytest.mark.parametrize("bad_parent", [INTEGER, DECIMAL, STRING, ListType(INTEGER), "root"])
    def test_parent_must_be_custom_type(self, bad_parent):
        with pytest.raises(TypeError):
            CustomType("bad", "Плохой", parent=bad_parent)  # type: ignore[arg-type]

    def test_duplicate_parameter_in_same_type_rejected(self):
        with pytest.raises(ValueError):
            CustomType(
                "dup",
                "Дубли",
                [Parameter("x", "X1", INTEGER), Parameter("x", "X2", INTEGER)],
            )

    def test_override_replaces_entire_parameter_without_mutating_parent(self):
        parent = CustomType(
            "design_doc",
            "КД",
            [
                Parameter(
                    "sheets",
                    "Листы",
                    INTEGER,
                    default=GroundValue(1, ground_type=INTEGER),
                    constraints=(Min(1), Max(50)),
                )
            ],
        )
        child = CustomType(
            "drawing",
            "Чертёж",
            [Parameter("sheets", "Листы чертежа", INTEGER, default=None, constraints=())],
            parent=parent,
        )

        assert child.parameters["sheets"].default is None
        assert child.parameters["sheets"].constraints == ()
        assert child.parameters["sheets"].title == "Листы чертежа"

        assert parent.parameters["sheets"].default == GroundValue(1, ground_type=INTEGER)
        assert parent.parameters["sheets"].constraints == (Min(1), Max(50))

    def test_override_changing_type_rejected_including_subtypes(self):
        item = CustomType("item", "Изделие")
        sub_item = CustomType("sub_item", "Подизделие", parent=item)

        base = CustomType(
            "base",
            "База",
            [
                Parameter("num", "Число", INTEGER),
                Parameter("ref", "Ссылка", item),
                Parameter("items", "Состав", ListType(item)),
            ],
        )

        with pytest.raises(TypeError):
            CustomType("c1", "C1", [Parameter("num", "Число", DECIMAL)], parent=base)
        with pytest.raises(TypeError):
            CustomType("c2", "C2", [Parameter("ref", "Ссылка", sub_item)], parent=base)
        with pytest.raises(TypeError):
            CustomType("c3", "C3", [Parameter("items", "Состав", ListType(sub_item))], parent=base)

    def test_type_parameter_maps_are_immutable(self):
        t = CustomType("t", "T", [Parameter("a", "A", INTEGER)])
        with pytest.raises(TypeError):
            t.parameters["b"] = Parameter("b", "B", INTEGER)  # type: ignore[index]
        with pytest.raises(TypeError):
            t.declared_parameters["b"] = Parameter("b", "B", INTEGER)  # type: ignore[index]


# --- 6. Объекты предметной области (CustomValue) ---


class TestCustomValue:
    def test_validate_payload_uses_effective_parameters(self):
        base = CustomType("base", "База", [Parameter("count", "Количество", INTEGER)])
        child_type = CustomType("child", "Потомок", parent=base)
        child = CustomValue(ObjectId("child-1"), child_type)

        child.validate_payload({"count": GroundValue(1, ground_type=INTEGER)})
        child.validate_payload({"count": None})

        with pytest.raises(KeyError, match="child.ghost"):
            child.validate_payload({"ghost": None})
        with pytest.raises(TypeError, match="несовместимо"):
            child.validate_payload({"count": GroundValue("1", ground_type=STRING)})
        with pytest.raises(TypeError, match="Value"):
            child.validate_payload({"count": 1})
        with pytest.raises(TypeError, match="отображение"):
            child.validate_payload([])

    def test_custom_value_requires_custom_type(self):
        with pytest.raises(TypeError, match="CustomType"):
            CustomValue(ObjectId("o-1"), INTEGER)

    def test_unknown_parameter_rejected_even_when_none(self):
        t = CustomType("order", "Заказ", [Parameter("amount", "Сумма", DECIMAL)])
        with pytest.raises(KeyError):
            CustomValue(ObjectId("o-1"), t, values={"ghost": GroundValue(1, ground_type=INTEGER)})
        with pytest.raises(KeyError):
            CustomValue(ObjectId("o-2"), t, values={"ghost": None})

    def test_default_vs_explicit_none_vs_empty_string_and_zero(self):
        default_tags = ListValue((GroundValue("draft", ground_type=STRING),), element_type=STRING)
        t = CustomType(
            "doc",
            "Документ",
            [
                Parameter("code", "Код", STRING, default=GroundValue("DEF", ground_type=STRING)),
                Parameter("count", "Счётчик", INTEGER, default=GroundValue(5, ground_type=INTEGER)),
                Parameter("note", "Заметка", STRING),
                Parameter("tags", "Теги", ListType(STRING), default=default_tags),
                Parameter("extra_tags", "Доп. теги", ListType(STRING)),
            ],
        )

        # Пропущенные поля берут default
        o_def = CustomValue(ObjectId("o-def"), t)
        assert o_def.value["code"] == GroundValue("DEF", ground_type=STRING)
        assert o_def.value["count"] == GroundValue(5, ground_type=INTEGER)
        assert "note" not in o_def.value
        assert o_def.value["tags"] == default_tags
        assert o_def.value["extra_tags"] == ListValue((), element_type=STRING)

        # Явный None отменяет default у скаляра, а состав сводит к ()
        o_none = CustomValue(
            ObjectId("o-none"),
            t,
            values={"code": None, "count": None, "tags": None},
        )
        assert "code" not in o_none.value
        assert "count" not in o_none.value
        assert o_none.value["tags"] == ListValue((), element_type=STRING)

        # Пустая строка и ноль — валидные заданные значения, не None
        o_falsy = CustomValue(
            ObjectId("o-falsy"),
            t,
            values={"code": GroundValue("", ground_type=STRING), "count": GroundValue(0, ground_type=INTEGER)},
        )
        assert o_falsy.value["code"] == GroundValue("", ground_type=STRING)
        assert o_falsy.value["count"] == GroundValue(0, ground_type=INTEGER)

    def test_single_custom_object_slot_accepts_subtype_rejects_supertype(self):
        item = CustomType("item", "Изделие")
        special = CustomType("special", "Специзделие", parent=item)
        other = CustomType("other", "Другое")
        line = CustomType("line", "Позиция", [Parameter("target", "Объект", item)])

        item_v = CustomValue(ObjectId("i-1"), item)
        spec_v = CustomValue(ObjectId("s-1"), special)
        other_v = CustomValue(ObjectId("o-1"), other)

        assert CustomValue(ObjectId("l-1"), line, {"target": item_v}).value["target"] == item_v
        assert CustomValue(ObjectId("l-2"), line, {"target": spec_v}).value["target"] == spec_v

        with pytest.raises(TypeError):
            CustomValue(ObjectId("l-3"), line, {"target": other_v})
        with pytest.raises(TypeError):
            CustomValue(ObjectId("l-4"), line, {"target": GroundValue("i-1", ground_type=STRING)})

    def test_out_of_range_object_loads_and_fails_constraints_check(self):
        gear = CustomType("gear", "Шестерня", [Parameter("teeth", "Зубья", INTEGER, constraints=(Min(10), Max(200)))])
        gearbox = CustomType(
            "gearbox",
            "Редуктор",
            [Parameter("gears", "Шестерни", ListType(gear), constraints=(MinQuantity(2), MaxQuantity(6)))],
        )

        g_small = CustomValue(ObjectId("gear-bad"), gear, {"teeth": GroundValue(5, ground_type=INTEGER)})
        gb_incomplete = CustomValue(
            ObjectId("gb-bad"),
            gearbox,
            {"gears": ListValue((g_small,), element_type=gear)},
        )

        teeth_val = g_small.value["teeth"].value
        assert not all(c.check(teeth_val) for c in gear.parameters["teeth"].constraints)

        gears_val = gb_incomplete.value["gears"].value
        assert not all(c.check(gears_val) for c in gearbox.parameters["gears"].constraints)

    def test_deep_composition_and_repr_no_crash(self):
        gear = CustomType("gear", "Шестерня", [Parameter("teeth", "Зубья", INTEGER)])
        gearbox = CustomType("gearbox", "Редуктор", [Parameter("gears", "Шестерни", ListType(gear))])
        drawing = CustomType("drawing", "Чертёж", [Parameter("gearboxes", "Редукторы", ListType(gearbox))])

        g1 = CustomValue(ObjectId("g-1"), gear, {"teeth": GroundValue(20, ground_type=INTEGER)})
        gb1 = CustomValue(ObjectId("gb-1"), gearbox, {"gears": ListValue((g1,), element_type=gear)})
        drw = CustomValue(ObjectId("drw-1"), drawing, {"gearboxes": ListValue((gb1,), element_type=gearbox)})

        nested_teeth = drw.value["gearboxes"].value[0].value["gears"].value[0].value["teeth"]
        assert nested_teeth == GroundValue(20, ground_type=INTEGER)
        assert "drw-1" in repr(drw)

    def test_immutability_and_defensive_copies(self):
        t = CustomType("order", "Заказ", [Parameter("amount", "Сумма", DECIMAL)])
        raw_values = {"amount": GroundValue(Decimal("100"), ground_type=DECIMAL)}
        raw_targets = [ObjectId("company-1")]
        raw_links = {"customer": raw_targets}

        obj = CustomValue(ObjectId("order-1"), t, values=raw_values, links=raw_links)

        raw_values["amount"] = GroundValue(Decimal("999999"), ground_type=DECIMAL)
        raw_targets.append(ObjectId("company-2"))
        raw_links["extra"] = [ObjectId("x-1")]

        assert obj.value["amount"] == GroundValue(Decimal("100"), ground_type=DECIMAL)
        assert obj.links["customer"] == (ObjectId("company-1"),)
        assert "extra" not in obj.links

        with pytest.raises(TypeError):
            obj.value["amount"] = GroundValue(Decimal("0"), ground_type=DECIMAL)  # type: ignore[index]
        with pytest.raises(TypeError):
            obj.links["customer"] = ()  # type: ignore[index]
        with pytest.raises(FrozenInstanceError):
            obj.id = ObjectId("order-2")  # type: ignore[misc]

    def test_comparison_uses_instance_identity(self):
        order_type = CustomType("order", "Заказ")
        first = CustomValue(ObjectId("order-1"), order_type)
        second = CustomValue(first.id, order_type)

        assert first != second
        assert len({first, second}) == 2

    def test_links_order_empty_and_mutual_references(self):
        order_t = CustomType("order", "Заказ")
        company_t = CustomType("company", "Фирма")

        order = CustomValue(
            ObjectId("order-1"),
            order_t,
            links={
                "reviewers": [ObjectId("u-2"), ObjectId("u-1")],
                "customer": [ObjectId("c-1")],
                "watchers": [],
            },
        )
        company = CustomValue(
            ObjectId("c-1"),
            company_t,
            links={"orders": [ObjectId("order-1")]},
        )

        assert order.links["reviewers"] == (ObjectId("u-2"), ObjectId("u-1"))
        assert order.links["watchers"] == ()
        assert company.links["orders"] == (ObjectId("order-1"),)


# --- 7. Модели процессов, сервиса и лога ---


class TestProcessAndServiceModels:
    def test_transition_lookup_returns_ordered_candidates_for_state_and_action(self):
        order_type = CustomType("order", "Заказ")
        draft = State("draft", "Черновик", is_initial=True)
        review = State("review", "Проверка")
        done = State("done", "Готово", is_final=True)
        submit = Action("submit", "Передать")
        cancel = Action("cancel", "Отменить")

        to_review = Transition(draft, review, action=submit)
        from_event = Transition(draft, review, on_event="customer_changed", source_link="customer")
        to_done = Transition(draft, done, action=submit)
        from_review = Transition(review, done, action=submit)
        cancelled = Transition(draft, done, action=cancel)
        transitions = (to_review, from_event, to_done, from_review, cancelled)

        template = ProcessTemplate("flow", "Процесс", order_type, draft, transitions=transitions)

        assert template.transitions == transitions
        assert template.transitions_for("draft", "submit") == (to_review, to_done)
        assert template.transitions_for("review", "submit") == (from_review,)
        assert template.transitions_for("draft", "cancel") == (cancelled,)
        assert template.transitions_for("draft", "customer_changed") == ()
        assert template.handlers_for("draft", "customer_changed") == (from_event,)

    def test_service_and_process_models_are_frozen(self):
        order_t = CustomType("order", "Заказ")
        s_draft = State("draft", "Черновик", is_initial=True, roles=frozenset({"manager"}))
        s_done = State("done", "Готов", is_final=True)
        act = Action("approve", "Утвердить")
        p1 = ClassPredicate(order_t)
        p2 = ClassPredicate(CustomType("other", "Другой"))
        assert p1 != p2

        tr = Transition(s_draft, s_done, action=act, condition=And(p1))
        tpl = ProcessTemplate(
            "tpl-1",
            "Процесс",
            order_t,
            s_draft,
            create_roles={"manager"},  # type: ignore[arg-type]
            actions={"approve": act},
            predicates={"p1": p1},
            states={"draft": s_draft, "done": s_done},
            transitions=[tr],  # type: ignore[arg-type]
        )
        assert isinstance(tpl.transitions, tuple)
        assert tpl.transitions[0].condition == And(p1)
        with pytest.raises(FrozenInstanceError):
            tr.condition.items = ()
        with pytest.raises(TypeError):
            tpl.states["new"] = s_done  # type: ignore[index]

        user = User("u-1", "Иван", roles={"manager"})  # type: ignore[arg-type]
        assert isinstance(user.roles, frozenset)

        entry = LogEntry("log-1", "command", "accepted", command={"type": "start"})
        assert entry.command is not None
        with pytest.raises(TypeError):
            entry.command["type"] = "hack"  # type: ignore[index]
