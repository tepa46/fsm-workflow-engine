from dataclasses import FrozenInstanceError
from decimal import Decimal
from pathlib import Path
import pytest

from fsm_workflow_engine.models import (
    DECIMAL,
    INTEGER,
    STRING,
    CustomValue,
    ListType,
    Literal,
    Max,
    MaxQuantity,
    Min,
    MinQuantity,
    ObjectId,
    Value,
)
from fsm_workflow_engine.parser import ConfigParseError, ParsedConfig, load_config, load_config_yaml


def _base_config() -> dict:
    return {
        "classes": [
            {
                "id": "base_order",
                "title": "Базовый заказ",
                "parameters": [
                    {
                        "id": "total_amount",
                        "title": "Сумма",
                        "type": "decimal",
                        "constraints": {"min": 0, "max": 10_000_000},
                    },
                    {
                        "id": "comment",
                        "title": "Комментарий",
                        "type": "string",
                        "default": "Без комментариев",
                    },
                ],
            },
            {
                "id": "order_item",
                "title": "Позиция заказа",
                "parameters": [
                    {"id": "sku", "title": "Артикул", "type": "string"},
                    {
                        "id": "quantity",
                        "title": "Количество",
                        "type": "integer",
                        "default": 1,
                        "constraints": {"min": 1, "max": 1000},
                    },
                ],
            },
            {
                "id": "supply_order",
                "title": "Заказ на поставку",
                "parent": "base_order",
                "parameters": [
                    {
                        "id": "total_amount",
                        "title": "Сумма заказа",
                        "type": "decimal",
                        "constraints": {"min": 100, "max": 1_000_000},
                    },
                    {
                        "id": "comment",
                        "title": "Примечание к поставке",
                        "type": "string",
                        "default": None,
                    },
                    {
                        "id": "items",
                        "title": "Позиции",
                        "type": "list[order_item]",
                        "constraints": {"min_quantity": 1, "max_quantity": 50},
                    },
                ],
            },
        ],
        "objects": [
            {
                "id": "item-1",
                "class": "order_item",
                "values": {"sku": "6204-2RS", "quantity": 10},
            },
            {
                "id": "item-2",
                "class": "order_item",
                "values": {"sku": "6305-ZZ"},
            },
            {
                "id": "order-1",
                "class": "supply_order",
                "values": {
                    "total_amount": 15000.5,
                    "items": ["item-1", "item-2"],
                },
                "links": {"customer": ["item-1"]},
            },
        ],
        "roles": [
            {"id": "manager", "title": "Менеджер"},
            {"id": "approver", "title": "Согласующий"},
        ],
        "users": [
            {"id": "ivanov", "name": "Иванов И.И.", "roles": ["manager"]},
        ],
        "processes": [
            {
                "id": "supply_order_flow",
                "title": "Процесс заказа на поставку",
                "class": "supply_order",
                "create_roles": ["manager"],
                "initial_state": "registration",
                "states": [
                    {"id": "registration", "title": "Регистрация", "is_initial": True, "roles": ["manager"]},
                    {"id": "approval", "title": "Согласование", "roles": ["approver"]},
                    {"id": "done", "title": "Завершён", "is_final": True},
                ],
                "actions": [
                    {"id": "submit", "title": "Отправить на согласование"},
                    {"id": "approve", "title": "Согласовать"},
                ],
                "predicates": [
                    {
                        "id": "amount_in_range",
                        "kind": "param",
                        "path": "total_amount",
                        "operator": "in_range",
                    },
                    {
                        "id": "items_qty_ok",
                        "kind": "param",
                        "path": "items",
                        "operator": "in_range",
                    },
                    {
                        "id": "is_base_order",
                        "kind": "class",
                        "target_class": "base_order",
                    },
                ],
                "transitions": [
                    {
                        "from": "registration",
                        "to": "approval",
                        "action": "submit",
                        "condition": [
                            [{"predicate": "amount_in_range"}, {"predicate": "items_qty_ok"}],
                            [{"predicate": "is_base_order", "negated": True}],
                        ],
                    },
                    {
                        "from": "approval",
                        "to": "done",
                        "action": "approve",
                    },
                ],
            }
        ],
    }


class TestParserSuccess:
    def test_parses_classes_inheritance_and_overrides(self):
        cfg = load_config(_base_config())
        assert isinstance(cfg, ParsedConfig)

        base = cfg.classes["base_order"]
        supply = cfg.classes["supply_order"]

        assert supply.parent is base
        assert supply.is_a(base)
        assert base.parameters["total_amount"].constraints == (Min(Decimal("0")), Max(Decimal("10000000")))
        assert supply.parameters["total_amount"].constraints == (Min(Decimal("100")), Max(Decimal("1000000")))
        assert base.parameters["comment"].default == Value(STRING, "Без комментариев")
        assert supply.parameters["comment"].default is None
        assert supply.parameters["items"].type == ListType(cfg.classes["order_item"])
        assert supply.parameters["items"].constraints == (MinQuantity(1), MaxQuantity(50))

    def test_parses_classes_defined_out_of_order(self):
        raw = _base_config()
        raw["classes"] = list(reversed(raw["classes"]))
        cfg = load_config(raw)
        assert cfg.classes["supply_order"].parent is cfg.classes["base_order"]

    def test_parses_objects_values_defaults_and_links(self):
        cfg = load_config(_base_config())

        item1 = cfg.objects[ObjectId("item-1")]
        item2 = cfg.objects[ObjectId("item-2")]
        order1 = cfg.objects[ObjectId("order-1")]

        assert item1.value["sku"] == Value(STRING, "6204-2RS")
        assert item1.value["quantity"] == Value(INTEGER, 10)
        assert item2.value["quantity"] == Value(INTEGER, 1)

        assert order1.value["total_amount"] == Value(DECIMAL, Decimal("15000.5"))
        assert "comment" not in order1.value
        assert order1.value["items"].value == (item1, item2)
        assert order1.links["customer"] == (ObjectId("item-1"),)

    def test_empty_values_and_links_and_boundary_numbers(self):
        raw = {
            "classes": [
                {
                    "id": "metric",
                    "title": "Метрика",
                    "parameters": [
                        {"id": "i", "title": "Целое", "type": "integer"},
                        {"id": "d", "title": "Дробное", "type": "decimal"},
                    ],
                }
            ],
            "objects": [
                {
                    "id": "m-zero",
                    "class": "metric",
                    "values": {"i": 0, "d": "-0.00"},
                    "links": {},
                },
                {
                    "id": "m-empty",
                    "class": "metric",
                },
            ],
        }
        cfg = load_config(raw)
        assert cfg.objects[ObjectId("m-zero")].value["i"] == Value(INTEGER, 0)
        assert cfg.objects[ObjectId("m-zero")].links == {}
        assert isinstance(cfg.objects[ObjectId("m-empty")], CustomValue)

    def test_explicit_null_suppresses_default_and_clears_list(self):
        raw = _base_config()
        raw["objects"].append(
            {
                "id": "item-null",
                "class": "order_item",
                "values": {"sku": "X-1", "quantity": None},
            }
        )
        raw["objects"].append(
            {
                "id": "order-null",
                "class": "supply_order",
                "values": {"items": None},
            }
        )
        cfg = load_config(raw)

        item_null = cfg.objects[ObjectId("item-null")]
        order_null = cfg.objects[ObjectId("order-null")]
        assert "quantity" not in item_null.value
        assert order_null.value["items"].value == ()

    def test_out_of_range_values_are_loaded_without_error(self):
        raw = _base_config()
        raw["objects"].append(
            {
                "id": "order-small",
                "class": "supply_order",
                "values": {"total_amount": 5, "items": []},
            }
        )
        cfg = load_config(raw)
        order_small = cfg.objects[ObjectId("order-small")]
        assert order_small.value["total_amount"] == Value(DECIMAL, Decimal("5"))
        assert order_small.value["items"].value == ()

    def test_parses_roles_users_and_process_templates(self):
        cfg = load_config(_base_config())

        assert cfg.roles["manager"].title == "Менеджер"
        assert cfg.users["ivanov"].roles == frozenset({"manager"})

        tpl = cfg.templates["supply_order"]
        assert tpl.id == "supply_order_flow"
        assert tpl.target_class is cfg.classes["supply_order"]
        assert tpl.initial_state is tpl.states["registration"]
        assert tpl.create_roles == frozenset({"manager"})

        tr0 = tpl.transitions[0]
        assert tr0.from_state is tpl.states["registration"]
        assert tr0.to_state is tpl.states["approval"]
        assert tr0.action is tpl.actions["submit"]
        assert tr0.condition == (
            (
                Literal(tpl.predicates["amount_in_range"], negated=False),
                Literal(tpl.predicates["items_qty_ok"], negated=False),
            ),
            (
                Literal(tpl.predicates["is_base_order"], negated=True),
            ),
        )
        assert tpl.transitions[1].condition == ()

    def test_initial_state_works_when_is_initial_false_without_conflict(self):
        raw = _base_config()
        raw["processes"][0]["states"][0]["is_initial"] = False
        cfg = load_config(raw)
        tpl = cfg.templates["supply_order"]
        assert tpl.initial_state.id == "registration"

    def test_nested_list_in_yaml_config(self, tmp_path: Path):
        yaml_file = tmp_path / "nested.yaml"
        yaml_file.write_text(
            """
classes:
  - id: grid
    title: Сетка
    parameters:
      - id: matrix
        title: Матрица
        type: list[list[integer]]
objects:
  - id: g-1
    class: grid
    values:
      matrix:
        - [1, 2]
        - []
""",
            encoding="utf-8",
        )
        cfg = load_config_yaml(yaml_file)
        outer = cfg.objects[ObjectId("g-1")].value["matrix"].value
        assert outer[0].value == (Value(INTEGER, 1), Value(INTEGER, 2))
        assert outer[1].value == ()


class TestParserValidationErrors:
    def test_parsed_config_is_immutable(self):
        cfg = load_config(_base_config())
        with pytest.raises(FrozenInstanceError):
            cfg.classes = {}  # type: ignore[misc]
        with pytest.raises(TypeError):
            cfg.objects[ObjectId("x")] = cfg.objects[ObjectId("item-1")]  # type: ignore[index]

    def test_inheritance_cycle_rejected(self):
        raw = {
            "classes": [
                {"id": "a", "title": "A", "parent": "b"},
                {"id": "b", "title": "B", "parent": "a"},
            ]
        }
        with pytest.raises(ConfigParseError, match="цикл"):
            load_config(raw)

    def test_object_reference_cycle_rejected(self):
        raw = {
            "classes": [
                {
                    "id": "node",
                    "title": "Узел",
                    "parameters": [{"id": "next", "title": "Следующий", "type": "node"}],
                }
            ],
            "objects": [
                {"id": "n-1", "class": "node", "values": {"next": "n-2"}},
                {"id": "n-2", "class": "node", "values": {"next": "n-1"}},
            ],
        }
        with pytest.raises(ConfigParseError, match="цикл"):
            load_config(raw)

    def test_unknown_keys_rejected_across_sections(self):
        raw_class = _base_config()
        raw_class["classes"][0]["typo_field"] = 123
        with pytest.raises(ConfigParseError, match="Неизвестные поля"):
            load_config(raw_class)

        raw_user = _base_config()
        raw_user["users"][0]["role"] = "manager"
        with pytest.raises(ConfigParseError, match="Неизвестные поля"):
            load_config(raw_user)

        raw_tr = _base_config()
        raw_tr["processes"][0]["transitions"][0]["target"] = "done"
        with pytest.raises(ConfigParseError, match="Неизвестные поля"):
            load_config(raw_tr)

    def test_unknown_link_target_rejected(self):
        raw = _base_config()
        raw["objects"][2]["links"] = {"customer": ["non-existent-id"]}
        with pytest.raises(ConfigParseError, match="несуществующий объект"):
            load_config(raw)

    def test_override_changing_parameter_type_rejected(self):
        raw = {
            "classes": [
                {
                    "id": "parent",
                    "title": "Родитель",
                    "parameters": [{"id": "x", "title": "X", "type": "integer"}],
                },
                {
                    "id": "child",
                    "title": "Потомок",
                    "parent": "parent",
                    "parameters": [{"id": "x", "title": "X", "type": "decimal"}],
                },
            ]
        }
        with pytest.raises(ConfigParseError):
            load_config(raw)

    def test_contradictory_bounds_rejected(self):
        raw = {
            "classes": [
                {
                    "id": "a",
                    "title": "A",
                    "parameters": [
                        {
                            "id": "n",
                            "title": "N",
                            "type": "integer",
                            "constraints": {"min": 100, "max": 10},
                        }
                    ],
                }
            ]
        }
        with pytest.raises(ConfigParseError):
            load_config(raw)

    def test_empty_dnf_disjunct_rejected(self):
        raw = _base_config()
        raw["processes"][0]["transitions"][0]["condition"] = [[]]
        with pytest.raises(ConfigParseError):
            load_config(raw)

    def test_comparison_predicate_without_value_rejected(self):
        raw = _base_config()
        raw["processes"][0]["predicates"].append(
            {
                "id": "bad_cmp",
                "kind": "param",
                "path": "total_amount",
                "operator": ">",
            }
        )
        with pytest.raises(ConfigParseError, match="требует value"):
            load_config(raw)

    def test_transition_without_action_and_without_on_event_rejected(self):
        raw = _base_config()
        raw["processes"][0]["transitions"].append(
            {
                "from": "registration",
                "to": "done",
            }
        )
        with pytest.raises(ConfigParseError, match="action или on_event"):
            load_config(raw)

    def test_duplicate_state_id_in_process_rejected(self):
        raw = _base_config()
        raw["processes"][0]["states"].append(
            {"id": "registration", "title": "Дубль"}
        )
        with pytest.raises(ConfigParseError, match="Дублирующийся id состояния"):
            load_config(raw)

    def test_unknown_parent_rejected(self):
        raw = {"classes": [{"id": "a", "title": "A", "parent": "missing"}]}
        with pytest.raises(ConfigParseError):
            load_config(raw)

    def test_unknown_parameter_type_rejected(self):
        raw = {
            "classes": [
                {
                    "id": "a",
                    "title": "A",
                    "parameters": [{"id": "x", "title": "X", "type": "unknown_type"}],
                }
            ]
        }
        with pytest.raises(ConfigParseError):
            load_config(raw)

    def test_bool_rejected_for_integer_value(self):
        raw = {
            "classes": [
                {
                    "id": "a",
                    "title": "A",
                    "parameters": [{"id": "count", "title": "Счёт", "type": "integer"}],
                }
            ],
            "objects": [{"id": "a-1", "class": "a", "values": {"count": True}}],
        }
        with pytest.raises(ConfigParseError):
            load_config(raw)

    @pytest.mark.parametrize("bad_dec", ["NaN", "Infinity", "-Infinity", float("nan"), float("inf")])
    def test_non_finite_decimal_rejected(self, bad_dec):
        raw = {
            "classes": [
                {
                    "id": "a",
                    "title": "A",
                    "parameters": [{"id": "price", "title": "Цена", "type": "decimal"}],
                }
            ],
            "objects": [{"id": "a-1", "class": "a", "values": {"price": bad_dec}}],
        }
        with pytest.raises(ConfigParseError):
            load_config(raw)

    def test_unknown_object_reference_in_composition_rejected(self):
        raw = {
            "classes": [
                {"id": "item", "title": "Позиция"},
                {
                    "id": "order",
                    "title": "Заказ",
                    "parameters": [{"id": "items", "title": "Состав", "type": "list[item]"}],
                },
            ],
            "objects": [
                {"id": "o-1", "class": "order", "values": {"items": ["missing-item"]}},
            ],
        }
        with pytest.raises(ConfigParseError):
            load_config(raw)

    def test_duplicate_process_template_for_same_class_rejected(self):
        raw = _base_config()
        raw["processes"].append(dict(raw["processes"][0], id="duplicate_flow"))
        with pytest.raises(ConfigParseError):
            load_config(raw)

    def test_multiple_initial_states_rejected(self):
        raw = _base_config()
        raw["processes"][0]["states"][1]["is_initial"] = True
        with pytest.raises(ConfigParseError, match="несколько начальных состояний"):
            load_config(raw)

    def test_default_on_custom_type_parameter_rejected(self):
        raw = {
            "classes": [
                {"id": "child", "title": "Потомок"},
                {
                    "id": "parent",
                    "title": "Родитель",
                    "parameters": [
                        {"id": "ref", "title": "Ссылка", "type": "child", "default": "c-1"}
                    ],
                },
            ],
            "objects": [{"id": "c-1", "class": "child"}],
        }
        with pytest.raises(ConfigParseError, match="не может иметь default"):
            load_config(raw)
