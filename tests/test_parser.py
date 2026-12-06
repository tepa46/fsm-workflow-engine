from dataclasses import FrozenInstanceError
from decimal import Decimal
from pathlib import Path
import pytest

from fsm_workflow_engine.domain.conditions import (
    Always,
    And,
    ComparisonPredicate,
    Not,
    Or,
)
from fsm_workflow_engine.domain.configuration import ParsedConfig
from fsm_workflow_engine.domain.objects import (
    CustomValue,
    DECIMAL,
    GroundValue,
    INTEGER,
    ListType,
    ListValue,
    Max,
    MaxQuantity,
    Min,
    MinQuantity,
    ObjectId,
    STRING,
    Value,
)
from fsm_workflow_engine.evaluation import ConditionEvaluator
from fsm_workflow_engine.parser import ConfigParseError, load_config, load_config_yaml
from fsm_workflow_engine.services import WorkflowSession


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
                        "id": "valid_amount",
                        "kind": "param",
                        "path": "total_amount",
                        "operator": "satisfies_constraints",
                    },
                    {
                        "id": "items_qty_ok",
                        "kind": "param",
                        "path": "items",
                        "operator": "satisfies_constraints",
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
                            [{"predicate": "valid_amount"}, {"predicate": "items_qty_ok"}],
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


@pytest.fixture
def nested_reference_config():
    raw = _base_config()
    raw["classes"].extend([
        {
            "id": "animal",
            "title": "Животное",
            "parameters": [
                {"id": "weight", "title": "Вес", "type": "integer", "constraints": {"min": 1}},
            ],
        },
        {
            "id": "dog",
            "title": "Собака",
            "parent": "animal",
            "parameters": [
                {"id": "weight", "title": "Вес", "type": "integer", "constraints": {"min": 10}},
            ],
        },
    ])
    raw["classes"][1]["parameters"].append({"id": "animal", "title": "Животное", "type": "animal"})
    raw["classes"][2]["parameters"].append({"id": "main_item", "title": "Основная позиция", "type": "order_item"})
    raw["objects"].extend([
        {"id": "animal-1", "class": "animal", "values": {"weight": 5}},
        {"id": "dog-1", "class": "dog", "values": {"weight": 5}},
    ])
    raw["objects"][0]["values"]["animal"] = "dog-1"
    raw["objects"][2]["values"]["main_item"] = "item-1"
    return raw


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
        assert base.parameters["comment"].default == GroundValue("Без комментариев", ground_type=STRING)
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

        assert item1.value["sku"] == GroundValue("6204-2RS", ground_type=STRING)
        assert item1.value["quantity"] == GroundValue(10, ground_type=INTEGER)
        assert item2.value["quantity"] == GroundValue(1, ground_type=INTEGER)

        assert order1.value["total_amount"] == GroundValue(Decimal("15000.5"), ground_type=DECIMAL)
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
        assert cfg.objects[ObjectId("m-zero")].value["i"] == GroundValue(0, ground_type=INTEGER)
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
        assert order_small.value["total_amount"] == GroundValue(Decimal("5"), ground_type=DECIMAL)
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
        assert tr0.condition == Or(
            And(tpl.predicates["valid_amount"], tpl.predicates["items_qty_ok"]),
            And(Not(tpl.predicates["is_base_order"])),
        )
        assert tpl.transitions[1].condition == Always()

    def test_single_reference_and_collection_paths_in_one_transition(self):
        raw = _base_config()
        raw["classes"][-1]["parameters"].append({"id": "main", "title": "Основная позиция", "type": "order_item"})
        raw["objects"][-1]["values"]["main"] = "item-1"
        process = raw["processes"][0]
        process["predicates"] = [
            {"id": "link", "kind": "param", "path": "main", "operator": "=", "value": "item-1"},
            {"id": "sku", "kind": "param", "path": "main.sku", "operator": "=", "value": "6204-2RS"},
            {"id": "qty", "kind": "param", "path": "items.quantity", "operator": "multiple_of", "value": 5,
             "aggregate": "exactly_one"},
        ]
        process["transitions"][0]["condition"] = [[{"predicate": key} for key in ("link", "sku", "qty")]]

        with pytest.raises(ConfigParseError, match="Неизвестный оператор 'multiple_of'"):
            load_config(raw, condition_config=ConditionEvaluator(aggregators={"exactly_one": any}).config)

        evaluator = ConditionEvaluator(
            aggregators={"exactly_one": lambda checks: sum(checks) == 1},
            operators={"multiple_of": lambda value, divisor: value.value % divisor.value == 0},
        )
        session = WorkflowSession.from_dict(raw, evaluator=evaluator)
        obj = session.objects[ObjectId("order-1")]
        assert session.config.templates["supply_order"].predicates["qty"].evaluate(obj)
        assert session.start_process("ivanov", "order-1").result == "accepted"
        actions = {entry.action.id: entry for entry in session.list_actions("ivanov", "order-1")}
        assert actions["submit"].executable
        assert session.run_action("ivanov", "order-1", "submit").state_after == "approval"

    @pytest.mark.parametrize(
        ("literal", "operand", "expected"),
        [
            (1, GroundValue(1, ground_type=INTEGER), False),
            (15000.5, GroundValue(Decimal("15000.5"), ground_type=DECIMAL), True),
            ("15000.5", GroundValue("15000.5", ground_type=STRING), True),
        ],
    )
    def test_comparison_wraps_scalar_literal(self, literal, operand, expected):
        raw = _base_config()
        raw["processes"][0]["predicates"].append(
            {"id": "amount_matches", "kind": "param", "path": "total_amount", "operator": "=", "value": literal}
        )

        config = load_config(raw)
        predicate = config.templates["supply_order"].predicates["amount_matches"]
        assert isinstance(predicate, ComparisonPredicate)
        assert predicate.comparison.operand == operand
        assert predicate.evaluate(config.objects[ObjectId("order-1")]) is expected

    @pytest.mark.parametrize(("animal_id", "expected"), [("dog-1", "accepted"), (None, "rejected")])
    def test_path_follows_two_single_references(self, nested_reference_config, animal_id, expected):
        raw = nested_reference_config
        raw["objects"][0]["values"]["animal"] = animal_id
        process = raw["processes"][0]
        process["predicates"].append({
            "id": "has_weight", "kind": "param", "path": "main_item.animal.weight", "operator": "filled",
        })
        process["transitions"][0]["condition"] = [[{"predicate": "has_weight"}]]

        session = WorkflowSession.from_dict(raw)
        assert session.start_process("ivanov", "order-1").result == "accepted"
        assert session.run_action("ivanov", "order-1", "submit").result == expected

    @pytest.mark.parametrize(("animal_id", "valid_weight"), [("animal-1", True), ("dog-1", False)])
    def test_satisfies_constraints_uses_constraints_of_the_final_parameter_owner(
        self, nested_reference_config, animal_id, valid_weight,
    ):
        raw = nested_reference_config
        raw["objects"][0]["values"]["animal"] = animal_id
        raw["processes"][0]["predicates"].extend([
            {"id": "animal", "kind": "param", "path": "main_item.animal", "operator": "satisfies_constraints"},
            {"id": "weight", "kind": "param", "path": "main_item.animal.weight", "operator": "satisfies_constraints"},
        ])

        config = load_config(raw)
        order = config.objects[ObjectId("order-1")]
        predicates = config.templates["supply_order"].predicates
        assert predicates["animal"].evaluate(order)
        assert predicates["weight"].evaluate(order) is valid_weight

    @pytest.mark.parametrize(("animal_id", "expected"), [("animal-1", "accepted"), ("dog-1", "rejected")])
    def test_collection_between_single_references(self, nested_reference_config, animal_id, expected):
        raw = nested_reference_config
        raw["classes"].append({
            "id": "group",
            "title": "Группа позиций",
            "parameters": [{"id": "items", "title": "Позиции", "type": "list[order_item]"}],
        })
        raw["classes"][2]["parameters"][-1]["type"] = "group"
        raw["objects"][0]["values"]["animal"] = "animal-1"
        raw["objects"][1]["values"]["animal"] = animal_id
        raw["objects"][2]["values"]["main_item"] = "group-1"
        raw["objects"].append({
            "id": "group-1", "class": "group", "values": {"items": ["item-1", "item-2"]},
        })
        process = raw["processes"][0]
        process["predicates"].append({
            "id": "valid_weights", "kind": "param", "path": "main_item.items.animal.weight",
            "operator": "satisfies_constraints", "aggregate": "all",
        })
        process["transitions"][0]["condition"] = [[{"predicate": "valid_weights"}]]

        session = WorkflowSession.from_dict(raw)
        assert session.start_process("ivanov", "order-1").result == "accepted"
        assert session.run_action("ivanov", "order-1", "submit").result == expected

    @pytest.mark.parametrize(
        ("numbers", "aggregate", "expected"),
        [
            ([3, 4], "all", True),
            ([1, 4, 5], "all", False),
            ([1, 4, 5], "any", True),
            ([1, 4, 5], None, True),
            ([], "all", True),
            ([], "any", False),
        ],
    )
    def test_number_list_comparison_with_and_without_aggregation(self, numbers, aggregate, expected):
        raw = _base_config()
        raw["classes"][-1]["parameters"].append({"id": "numbers", "title": "Числа", "type": "list[integer]"})
        raw["objects"][-1]["values"]["numbers"] = numbers
        raw["processes"][0]["predicates"].append({
            "id": "greater_than_two", "kind": "param", "path": "numbers",
            "operator": ">", "value": 2, "aggregate": aggregate,
        })

        config = load_config(raw)
        predicate = config.templates["supply_order"].predicates["greater_than_two"]
        assert predicate.evaluate(config.objects[ObjectId("order-1")]) is expected

    @pytest.mark.parametrize("path", ["items.quantity", "numbers"])
    def test_any_stops_evaluating_after_first_match(self, path):
        raw = _base_config()
        raw["classes"][-1]["parameters"].append({"id": "numbers", "title": "Числа", "type": "list[integer]"})
        raw["objects"][-1]["values"]["numbers"] = [10, 1]
        raw["processes"][0]["predicates"].append({
            "id": "matches", "kind": "param", "path": path,
            "operator": "record_and_compare", "value": 10, "aggregate": "any",
        })
        compared = []

        def record_and_compare(left: Value, right: Value) -> bool:
            compared.append(left.value)
            return left.value == right.value

        evaluator = ConditionEvaluator(operators={"record_and_compare": record_and_compare})
        config = load_config(raw, condition_config=evaluator.config)
        predicate = config.templates["supply_order"].predicates["matches"]

        assert predicate.evaluate(config.objects[ObjectId("order-1")])
        assert compared == [10]

    def test_registered_comparison_receives_list_and_scalar_values(self):
        raw = _base_config()
        raw["classes"][-1]["parameters"].append({"id": "numbers", "title": "Числа", "type": "list[integer]"})
        raw["objects"][-1]["values"]["numbers"] = [3, 10]
        raw["processes"][0]["predicates"].append({
            "id": "has_ten", "kind": "param", "path": "numbers", "operator": "contains", "value": 10,
        })

        def contains(left: Value, right: Value) -> bool:
            assert isinstance(left, ListValue)
            assert isinstance(right, GroundValue)
            return right in left.value

        evaluator = ConditionEvaluator(operators={"contains": contains})
        config = load_config(raw, condition_config=evaluator.config)
        obj = config.objects[ObjectId("order-1")]

        assert config.templates["supply_order"].predicates["has_ten"].evaluate(obj)

    def test_related_process_predicate_rejects_action_when_target_is_not_running(self):
        raw = _base_config()
        proc = raw["processes"][0]
        proc["predicates"].append({
            "id": "verified", "kind": "process", "link": "customer", "field": "state",
            "operator": "=", "value": "verified", "aggregate": "all",
        })
        proc["transitions"][0]["condition"] = [[{"predicate": "verified"}]]

        session = WorkflowSession.from_dict(raw)
        assert session.start_process("ivanov", "order-1").result == "accepted"
        result = session.run_action("ivanov", "order-1", "submit")
        assert result.result == "rejected"
        assert result.state_before == result.state_after == "registration"

    @pytest.mark.parametrize(
        ("path", "aggregate", "message"),
        [
            ("items.quantity", "unknown", "Неизвестный агрегатор"),
            ("items.quantity", None, "требуется агрегатор"),
            ("main.quantity", "any", "требуется список"),
            ("items..quantity", "all", "Некорректный путь"),
            ("items.related_orders.total_amount", "all", "можно обойти только один список"),
            ("items", "all", "требует оператор сравнения"),
            ("total_amount.quantity", None, "должен проходить через объект"),
        ],
    )
    def test_invalid_path_or_aggregate_reports_error(self, path, aggregate, message):
        raw = _base_config()
        raw["classes"][-1]["parameters"].append({"id": "main", "title": "Основная позиция", "type": "order_item"})
        raw["classes"][1]["parameters"].append(
            {"id": "related_orders", "title": "Связанные заказы", "type": "list[base_order]"}
        )
        raw["processes"][0]["predicates"].append(
            {"id": "invalid", "kind": "param", "path": path, "operator": "filled", "aggregate": aggregate}
        )

        with pytest.raises(ConfigParseError, match=message):
            load_config(raw)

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
        matrix = cfg.objects[ObjectId("g-1")].value["matrix"]
        row_type = ListType(INTEGER)
        items = (GroundValue(1, ground_type=INTEGER), GroundValue(2, ground_type=INTEGER))
        assert matrix == ListValue(
            (
                ListValue(items, element_type=INTEGER),
                ListValue((), element_type=INTEGER),
            ),
            element_type=row_type,
        )
        assert matrix.type == ListType(row_type)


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

    def test_contradictory_bounds_reject_transition_at_runtime(self):
        raw = _base_config()
        raw["classes"][2]["parameters"][0]["constraints"] = {"min": 100, "max": 10}
        session = WorkflowSession.from_dict(raw)

        assert session.start_process("ivanov", "order-1").result == "accepted"
        result = session.run_action("ivanov", "order-1", "submit")

        assert result.result == "rejected"
        assert result.state_after == "registration"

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

    @pytest.mark.parametrize("literal", [True, ["A", "B"], {"code": "A"}])
    def test_comparison_rejects_non_scalar_literal(self, literal):
        raw = _base_config()
        raw["processes"][0]["predicates"].append(
            {"id": "bad_cmp", "kind": "param", "path": "total_amount", "operator": "=", "value": literal}
        )

        with pytest.raises(ConfigParseError, match="Ожидалась строка или число"):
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
