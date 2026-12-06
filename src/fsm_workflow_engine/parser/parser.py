"""Загрузка и разбор YAML-конфигурации процессов."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

import yaml

from ..domain.conditions import (
    Aggregate,
    Always,
    And,
    ClassPredicate,
    CollectionPredicate,
    CollectionValuePredicate,
    Comparison,
    ComparisonPredicate,
    Expression,
    FilledPredicate,
    Not,
    Or,
    ProcessPredicate,
    ReferencePredicate,
    SatisfiesConstraints,
)
from ..domain.configuration import ParsedConfig
from ..domain.objects import (
    DECIMAL,
    INTEGER,
    STRING,
    Constraint,
    CustomType,
    CustomValue,
    GroundValue,
    ListType,
    ListValue,
    Max,
    MaxQuantity,
    Min,
    MinQuantity,
    ObjectId,
    Parameter,
    Type,
    Value,
)
from ..domain.processes import Action, EmitRule, ProcessTemplate, Role, State, Transition, User
from ..evaluation import DEFAULT_CONDITION_CONFIG, ConditionConfig

ALLOWED_PROCESS_FIELDS = frozenset({"state", "last_action"})


class ConfigParseError(ValueError):
    """Ошибка структуры, типов или ссылочной целостности конфигурации."""


def load_config_yaml(
    path: str | Path, *, condition_config: ConditionConfig = DEFAULT_CONDITION_CONFIG,
) -> ParsedConfig:
    file_path = Path(path)
    try:
        content = file_path.read_text(encoding="utf-8")
    except OSError as exc:
        raise ConfigParseError(f"Не удалось прочитать файл конфигурации {file_path}: {exc}") from exc

    try:
        raw = yaml.safe_load(content)
    except yaml.YAMLError as exc:
        raise ConfigParseError(f"Ошибка синтаксиса YAML в {file_path}: {exc}") from exc

    if raw is None:
        raw = {}
    if not isinstance(raw, Mapping):
        raise ConfigParseError("Корень YAML-конфигурации должен быть отображением (mapping)")
    return load_config(raw, condition_config=condition_config)


def load_config(
    data: Mapping[str, Any], *, condition_config: ConditionConfig = DEFAULT_CONDITION_CONFIG,
) -> ParsedConfig:
    if not isinstance(data, Mapping):
        raise ConfigParseError("Конфигурация должна быть отображением (mapping)")

    _check_allowed_keys(
        data,
        {"classes", "objects", "roles", "users", "processes"},
        "корне конфигурации",
    )

    classes = _parse_classes(_require_list_or_empty(data, "classes", "корне конфигурации"))
    objects = _parse_objects(_require_list_or_empty(data, "objects", "корне конфигурации"), classes)
    roles = _parse_roles(_require_list_or_empty(data, "roles", "корне конфигурации"))
    users = _parse_users(_require_list_or_empty(data, "users", "корне конфигурации"), roles)
    templates = _parse_templates(
        _require_list_or_empty(data, "processes", "корне конфигурации"),
        classes,
        roles,
        condition_config,
    )

    return ParsedConfig(
        classes=classes,
        objects=objects,
        roles=roles,
        users=users,
        templates=templates,
    )


# --- 1. Парсинг классов (двухпроходный с учётом parent и циклов) ---


def _parse_classes(raw_classes: list[Any]) -> dict[str, CustomType]:
    raw_by_id: dict[str, Mapping[str, Any]] = {}
    for item in raw_classes:
        if not isinstance(item, Mapping):
            raise ConfigParseError("Элемент списка classes должен быть отображением")
        _check_allowed_keys(item, {"id", "title", "parent", "parameters"}, "класса")
        cid = _require_non_empty_str(item, "id", "класса")
        if cid in raw_by_id:
            raise ConfigParseError(f"Дублирующийся id класса: {cid!r}")
        raw_by_id[cid] = item

    # Проход 1: строим иерархию parent и проверяем отсутствие циклов наследования
    parents_resolved: dict[str, CustomType | None] = {}
    visiting_parents: list[str] = []

    def resolve_parent(cid: str) -> CustomType | None:
        if cid in parents_resolved:
            return parents_resolved[cid]
        if cid in visiting_parents:
            cycle = " -> ".join([*visiting_parents[visiting_parents.index(cid) :], cid])
            raise ConfigParseError(f"Обнаружен цикл наследования классов: {cycle}")
        if cid not in raw_by_id:
            raise ConfigParseError(f"Неизвестный класс или родительский класс: {cid!r}")

        visiting_parents.append(cid)
        try:
            spec = raw_by_id[cid]
            _require_non_empty_str(spec, "title", f"класса {cid!r}")
            parent_type: CustomType | None = None
            if "parent" in spec and spec["parent"] is not None:
                parent_id = _require_non_empty_str(spec, "parent", f"parent класса {cid!r}")
                if parent_id not in raw_by_id:
                    raise ConfigParseError(f"Неизвестный родительский класс {parent_id!r} у {cid!r}")
                parent_type = _get_or_build_type(parent_id)
            parents_resolved[cid] = parent_type
            return parent_type
        finally:
            visiting_parents.pop()

    # Проход 2: сборка CustomType с параметрами и ссылочными типами
    built_types: dict[str, CustomType] = {}
    building_types: set[str] = set()

    def _get_or_build_type(cid: str) -> CustomType:
        if cid in built_types:
            return built_types[cid]
        if cid not in raw_by_id:
            raise ConfigParseError(f"Неизвестный класс: {cid!r}")

        parent_type = resolve_parent(cid)
        spec = raw_by_id[cid]
        title = _require_non_empty_str(spec, "title", f"класса {cid!r}")

        if cid in building_types:
            # Для взаимных ссылок через параметры создаём заготовку с уже известным parent
            return CustomType(cid, title, [], parent=parent_type)

        building_types.add(cid)
        try:
            raw_params = _require_list_or_empty(spec, "parameters", f"класса {cid!r}")
            params: list[Parameter] = []
            for raw_param in raw_params:
                if not isinstance(raw_param, Mapping):
                    raise ConfigParseError(f"Параметр класса {cid!r} должен быть отображением")
                params.append(_build_parameter(raw_param, resolve_type_ref, cid))

            try:
                custom_type = CustomType(cid, title, params, parent=parent_type)
            except (TypeError, ValueError) as exc:
                raise ConfigParseError(f"Ошибка сборки класса {cid!r}: {exc}") from exc

            built_types[cid] = custom_type
            return custom_type
        finally:
            building_types.discard(cid)

    def resolve_type_ref(type_spec: str) -> Type:
        if type_spec == "integer":
            return INTEGER
        if type_spec == "decimal":
            return DECIMAL
        if type_spec == "string":
            return STRING
        if type_spec.startswith("list["):
            inner = _extract_list_inner_type(type_spec)
            return ListType(resolve_type_ref(inner))
        if type_spec in raw_by_id:
            return _get_or_build_type(type_spec)
        raise ConfigParseError(f"Неизвестный тип параметра: {type_spec!r}")

    for cid in raw_by_id:
        _get_or_build_type(cid)

    return built_types


def _extract_list_inner_type(type_spec: str) -> str:
    if not type_spec.startswith("list[") or not type_spec.endswith("]"):
        raise ConfigParseError(f"Некорректный синтаксис списочного типа: {type_spec!r}")
    depth = 0
    closing_idx = -1
    for idx, ch in enumerate(type_spec):
        if ch == "[":
            depth += 1
        elif ch == "]":
            depth -= 1
            if depth == 0:
                closing_idx = idx
                break
    if depth != 0 or closing_idx != len(type_spec) - 1:
        raise ConfigParseError(f"Некорректные скобки в списочном типе: {type_spec!r}")
    inner = type_spec[5:-1].strip()
    if not inner:
        raise ConfigParseError(f"Пустой тип элемента в {type_spec!r}")
    return inner


def _build_parameter(
    raw_param: Mapping[str, Any],
    resolve_type_ref: Callable[[str], Type],
    class_id: str,
) -> Parameter:
    _check_allowed_keys(
        raw_param,
        {"id", "title", "type", "default", "constraints"},
        f"параметра класса {class_id!r}",
    )
    pid = _require_non_empty_str(raw_param, "id", f"параметра класса {class_id!r}")
    title = _require_non_empty_str(raw_param, "title", f"параметра {class_id}.{pid}")
    type_name = _require_non_empty_str(raw_param, "type", f"параметра {class_id}.{pid}")
    param_type = resolve_type_ref(type_name)

    constraints = _build_constraints(raw_param.get("constraints"), param_type, f"{class_id}.{pid}")

    default_val: Value | None = None
    if "default" in raw_param and raw_param["default"] is not None:
        if isinstance(param_type, CustomType):
            raise ConfigParseError(
                f"Параметр ссылочного типа {param_type.id!r} в {class_id}.{pid} не может иметь default"
            )
        default_val = _convert_scalar_or_empty_list(
            raw_param["default"],
            param_type,
            f"default параметра {class_id}.{pid}",
        )

    try:
        return Parameter(
            id=pid,
            title=title,
            type=param_type,
            default=default_val,
            constraints=constraints,
        )
    except (TypeError, ValueError) as exc:
        raise ConfigParseError(f"Некорректное описание параметра {class_id}.{pid}: {exc}") from exc


def _build_constraints(
    raw_constraints: Any,
    param_type: Type,
    ctx: str,
) -> tuple[Constraint, ...]:
    if raw_constraints is None:
        return ()
    if not isinstance(raw_constraints, Mapping):
        raise ConfigParseError(f"Поле constraints у {ctx} должно быть отображением")

    _check_allowed_keys(
        raw_constraints,
        {"min", "max", "min_quantity", "max_quantity"},
        f"constraints у {ctx}",
    )

    result: list[Constraint] = []
    for key, bound in raw_constraints.items():
        if bound is None:
            continue
        try:
            if key == "min":
                result.append(Min(_to_number(bound, param_type, f"{ctx}.min")))
            elif key == "max":
                result.append(Max(_to_number(bound, param_type, f"{ctx}.max")))
            elif key == "min_quantity":
                result.append(MinQuantity(_to_int(bound, f"{ctx}.min_quantity")))
            elif key == "max_quantity":
                result.append(MaxQuantity(_to_int(bound, f"{ctx}.max_quantity")))
        except (TypeError, ValueError) as exc:
            raise ConfigParseError(f"Ошибка ограничения {key!r} у {ctx}: {exc}") from exc
    return tuple(result)


# --- 2. Парсинг объектов (двухпроходный для ссылок в составе и links) ---


def _parse_objects(
    raw_objects: list[Any],
    classes: Mapping[str, CustomType],
) -> dict[ObjectId, CustomValue]:
    raw_by_id: dict[ObjectId, Mapping[str, Any]] = {}
    for item in raw_objects:
        if not isinstance(item, Mapping):
            raise ConfigParseError("Элемент списка objects должен быть отображением")
        _check_allowed_keys(item, {"id", "class", "values", "links"}, "объекта")
        oid = ObjectId(_require_non_empty_str(item, "id", "объекта"))
        if oid in raw_by_id:
            raise ConfigParseError(f"Дублирующийся id объекта: {oid!r}")
        raw_by_id[oid] = item

    built: dict[ObjectId, CustomValue] = {}
    visiting: list[ObjectId] = []

    def build_object(oid: ObjectId) -> CustomValue:
        if oid in built:
            return built[oid]
        if oid in visiting:
            cycle = " -> ".join([str(x) for x in [*visiting[visiting.index(oid) :], oid]])
            raise ConfigParseError(f"Обнаружен цикл вложенности объектов: {cycle}")
        if oid not in raw_by_id:
            raise ConfigParseError(f"Ссылка на несуществующий объект: {oid!r}")

        visiting.append(oid)
        try:
            spec = raw_by_id[oid]
            class_id = _require_non_empty_str(spec, "class", f"объекта {oid!r}")
            if class_id not in classes:
                raise ConfigParseError(f"Неизвестный класс {class_id!r} у объекта {oid!r}")
            obj_type = classes[class_id]

            raw_values = spec.get("values")
            if raw_values is None:
                raw_values = {}
            if not isinstance(raw_values, Mapping):
                raise ConfigParseError(f"Поле values объекта {oid!r} должно быть отображением")

            converted_values: dict[str, Value | None] = {}
            for param_name, raw_val in raw_values.items():
                if not isinstance(param_name, str) or param_name not in obj_type.parameters:
                    raise ConfigParseError(
                        f"Неизвестный параметр {class_id}.{param_name!r} у объекта {oid!r}"
                    )
                param = obj_type.parameters[param_name]
                if raw_val is None:
                    converted_values[param_name] = None
                else:
                    converted_values[param_name] = _convert_value(
                        raw_val,
                        param.type,
                        build_object,
                        f"{oid}.{param_name}",
                    )

            raw_links = spec.get("links")
            if raw_links is None:
                raw_links = {}
            if not isinstance(raw_links, Mapping):
                raise ConfigParseError(f"Поле links объекта {oid!r} должно быть отображением")

            links: dict[str, tuple[ObjectId, ...]] = {}
            for link_name, targets in raw_links.items():
                if not isinstance(link_name, str) or not link_name:
                    raise ConfigParseError(f"Некорректное имя связи у объекта {oid!r}: {link_name!r}")
                if targets is None:
                    links[link_name] = ()
                elif isinstance(targets, list):
                    resolved_targets: list[ObjectId] = []
                    for idx, target in enumerate(targets):
                        if not isinstance(target, str) or not target:
                            raise ConfigParseError(
                                f"Некорректный target в {oid}.links.{link_name}[{idx}]: {target!r}"
                            )
                        target_id = ObjectId(target)
                        if target_id not in raw_by_id:
                            raise ConfigParseError(
                                f"Связь {oid}.links.{link_name}[{idx}] ссылается на несуществующий объект {target_id!r}"
                            )
                        resolved_targets.append(target_id)
                    links[link_name] = tuple(resolved_targets)
                else:
                    raise ConfigParseError(f"Связь {oid}.links.{link_name} должна быть списком id или null")

            try:
                obj = CustomValue(oid, obj_type, values=converted_values, links=links)
            except (TypeError, ValueError, KeyError) as exc:
                raise ConfigParseError(f"Ошибка создания объекта {oid!r}: {exc}") from exc

            built[oid] = obj
            return obj
        finally:
            visiting.pop()

    for oid in raw_by_id:
        build_object(oid)

    return built


def _convert_scalar_or_empty_list(raw: Any, expected_type: Type, ctx: str) -> Value:
    if expected_type is INTEGER:
        return GroundValue(_to_int(raw, ctx), ground_type=INTEGER)
    if expected_type is DECIMAL:
        return GroundValue(_to_decimal(raw, ctx), ground_type=DECIMAL)
    if expected_type is STRING:
        if not isinstance(raw, str):
            raise ConfigParseError(f"Ожидалась строка для {ctx}, получено {type(raw).__name__}")
        return GroundValue(raw, ground_type=STRING)
    if isinstance(expected_type, ListType):
        if isinstance(raw, (list, tuple)) and len(raw) == 0:
            return ListValue((), element_type=expected_type.element_type)
        raise ConfigParseError(f"Непустой default для списочного параметра {ctx} не поддерживается")
    raise ConfigParseError(f"Неподдерживаемый default для типа {expected_type.id} в {ctx}")


def _convert_value(
    raw: Any,
    expected_type: Type,
    resolve_object: Callable[[ObjectId], CustomValue],
    ctx: str,
) -> Value:
    try:
        if expected_type is INTEGER:
            return GroundValue(_to_int(raw, ctx), ground_type=INTEGER)
        if expected_type is DECIMAL:
            return GroundValue(_to_decimal(raw, ctx), ground_type=DECIMAL)
        if expected_type is STRING:
            if not isinstance(raw, str):
                raise ConfigParseError(f"Ожидалась строка для {ctx}, получено {type(raw).__name__}")
            return GroundValue(raw, ground_type=STRING)
        if isinstance(expected_type, CustomType):
            if not isinstance(raw, str) or not raw:
                raise ConfigParseError(f"Ожидался строковый id объекта для {ctx}")
            target = resolve_object(ObjectId(raw))
            if not target.type.is_a(expected_type):
                raise ConfigParseError(
                    f"Объект {raw!r} имеет класс {target.type.id!r}, несовместимый с {expected_type.id!r}"
                )
            return target
        if isinstance(expected_type, ListType):
            if not isinstance(raw, list):
                raise ConfigParseError(f"Ожидался список для {ctx}")
            items = tuple(
                _convert_value(item, expected_type.element_type, resolve_object, f"{ctx}[{idx}]")
                for idx, item in enumerate(raw)
            )
            return ListValue(items, element_type=expected_type.element_type)
    except (TypeError, ValueError) as exc:
        raise ConfigParseError(f"Некорректное значение для {ctx}: {exc}") from exc

    raise ConfigParseError(f"Неизвестный тип {expected_type!r} в {ctx}")


# --- 3. Роли, пользователи и шаблоны процессов ---


def _parse_roles(raw_roles: list[Any]) -> dict[str, Role]:
    roles: dict[str, Role] = {}
    for item in raw_roles:
        if not isinstance(item, Mapping):
            raise ConfigParseError("Элемент списка roles должен быть отображением")
        _check_allowed_keys(item, {"id", "title"}, "роли")
        rid = _require_non_empty_str(item, "id", "роли")
        if rid in roles:
            raise ConfigParseError(f"Дублирующийся id роли: {rid!r}")
        roles[rid] = Role(rid, _require_non_empty_str(item, "title", f"роли {rid!r}"))
    return roles


def _parse_users(raw_users: list[Any], roles: Mapping[str, Role]) -> dict[str, User]:
    users: dict[str, User] = {}
    for item in raw_users:
        if not isinstance(item, Mapping):
            raise ConfigParseError("Элемент списка users должен быть отображением")
        _check_allowed_keys(item, {"id", "name", "roles"}, "пользователя")
        uid = _require_non_empty_str(item, "id", "пользователя")
        if uid in users:
            raise ConfigParseError(f"Дублирующийся id пользователя: {uid!r}")
        name = _require_non_empty_str(item, "name", f"пользователя {uid!r}")
        user_roles = _require_str_set(item.get("roles"), f"roles пользователя {uid!r}")
        unknown = user_roles - set(roles.keys())
        if unknown:
            raise ConfigParseError(f"Неизвестные роли у пользователя {uid!r}: {sorted(unknown)}")
        users[uid] = User(uid, name, roles=user_roles)
    return users


def _parse_templates(
    raw_processes: list[Any],
    classes: Mapping[str, CustomType],
    roles: Mapping[str, Role],
    condition_config: ConditionConfig,
) -> dict[str, ProcessTemplate]:
    templates: dict[str, ProcessTemplate] = {}
    for proc in raw_processes:
        if not isinstance(proc, Mapping):
            raise ConfigParseError("Элемент списка processes должен быть отображением")
        _check_allowed_keys(
            proc,
            {"id", "title", "class", "create_roles", "initial_state", "states", "actions", "predicates", "transitions"},
            "процесса",
        )
        pid = _require_non_empty_str(proc, "id", "процесса")
        title = _require_non_empty_str(proc, "title", f"процесса {pid!r}")
        class_id = _require_non_empty_str(proc, "class", f"процесса {pid!r}")
        if class_id not in classes:
            raise ConfigParseError(f"Процесс {pid!r} ссылается на неизвестный класс {class_id!r}")
        if class_id in templates:
            raise ConfigParseError(f"Для класса {class_id!r} задано более одного шаблона процесса")

        create_roles = _require_str_set(proc.get("create_roles"), f"create_roles процесса {pid!r}")
        unknown_create_roles = create_roles - set(roles.keys())
        if unknown_create_roles:
            raise ConfigParseError(
                f"Неизвестные create_roles в процессе {pid!r}: {sorted(unknown_create_roles)}"
            )

        states = _parse_states(_require_list_or_empty(proc, "states", f"states процесса {pid!r}"), roles, pid)
        init_id = _require_non_empty_str(proc, "initial_state", f"процесса {pid!r}")
        if init_id not in states:
            raise ConfigParseError(f"Начальное состояние {init_id!r} не найдено в процессе {pid!r}")

        initial_flags = [sid for sid, st in states.items() if st.is_initial]
        if len(initial_flags) > 1:
            raise ConfigParseError(
                f"В процессе {pid!r} задано несколько начальных состояний (is_initial=True): {initial_flags}"
            )
        if initial_flags and initial_flags[0] != init_id:
            raise ConfigParseError(
                f"Состояние с is_initial=True ({initial_flags[0]!r}) не совпадает с initial_state ({init_id!r}) в {pid!r}"
            )

        actions = _parse_actions(_require_list_or_empty(proc, "actions", f"actions процесса {pid!r}"), pid)
        predicates = _parse_predicates(
            _require_list_or_empty(proc, "predicates", f"predicates процесса {pid!r}"),
            classes,
            classes[class_id],
            condition_config,
            pid,
        )
        transitions = _parse_transitions(
            _require_list_or_empty(proc, "transitions", f"transitions процесса {pid!r}"),
            states,
            actions,
            predicates,
            pid,
        )

        templates[class_id] = ProcessTemplate(
            id=pid,
            title=title,
            target_class=classes[class_id],
            initial_state=states[init_id],
            create_roles=create_roles,
            actions=actions,
            predicates=predicates,
            states=states,
            transitions=tuple(transitions),
        )

    return templates


def _parse_states(
    raw_states: list[Any],
    roles: Mapping[str, Role],
    proc_id: str,
) -> dict[str, State]:
    states: dict[str, State] = {}
    for st in raw_states:
        if not isinstance(st, Mapping):
            raise ConfigParseError(f"Состояние в процессе {proc_id!r} должно быть отображением")
        _check_allowed_keys(st, {"id", "title", "is_initial", "is_final", "roles"}, f"состояния процесса {proc_id!r}")
        sid = _require_non_empty_str(st, "id", f"состояния процесса {proc_id!r}")
        if sid in states:
            raise ConfigParseError(f"Дублирующийся id состояния {sid!r} в процессе {proc_id!r}")
        st_roles = _require_str_set(st.get("roles"), f"roles состояния {proc_id}.{sid}")
        unknown_roles = st_roles - set(roles.keys())
        if unknown_roles:
            raise ConfigParseError(f"Неизвестные роли в состоянии {proc_id}.{sid}: {sorted(unknown_roles)}")
        states[sid] = State(
            id=sid,
            title=_require_non_empty_str(st, "title", f"состояния {proc_id}.{sid}"),
            is_initial=_require_bool_or_default(st, "is_initial", False, f"is_initial состояния {proc_id}.{sid}"),
            is_final=_require_bool_or_default(st, "is_final", False, f"is_final состояния {proc_id}.{sid}"),
            roles=st_roles,
        )
    return states


def _parse_actions(raw_actions: list[Any], proc_id: str) -> dict[str, Action]:
    actions: dict[str, Action] = {}
    for act in raw_actions:
        if not isinstance(act, Mapping):
            raise ConfigParseError(f"Действие в процессе {proc_id!r} должно быть отображением")
        _check_allowed_keys(act, {"id", "title"}, f"действия процесса {proc_id!r}")
        aid = _require_non_empty_str(act, "id", f"действия процесса {proc_id!r}")
        if aid in actions:
            raise ConfigParseError(f"Дублирующийся id действия {aid!r} в процессе {proc_id!r}")
        actions[aid] = Action(aid, _require_non_empty_str(act, "title", f"действия {proc_id}.{aid}"))
    return actions


def _parse_predicates(
    raw_predicates: list[Any],
    classes: Mapping[str, CustomType],
    target_class: CustomType,
    condition_config: ConditionConfig,
    proc_id: str,
) -> dict[str, Expression]:
    predicates: dict[str, Expression] = {}

    for pred in raw_predicates:
        if not isinstance(pred, Mapping):
            raise ConfigParseError(f"Предикат в процессе {proc_id!r} должен быть отображением")

        _check_allowed_keys(
            pred,
            {"id", "kind", "path", "operator", "value", "aggregate", "target_class", "link", "field"},
            f"предиката процесса {proc_id!r}",
        )
        pr_id = _require_non_empty_str(pred, "id", f"предиката процесса {proc_id!r}")
        if pr_id in predicates:
            raise ConfigParseError(f"Дублирующийся id предиката {pr_id!r} в процессе {proc_id!r}")

        context = f"предиката {proc_id}.{pr_id}"
        aggregate_name = pred.get("aggregate")
        aggregate = None
        if aggregate_name is not None:
            if not isinstance(aggregate_name, str) or aggregate_name not in condition_config.aggregators:
                raise ConfigParseError(f"Неизвестный агрегатор {aggregate_name!r} у {context}")
            aggregate = condition_config.aggregators[aggregate_name]

        kind = _require_non_empty_str(pred, "kind", context)
        expression: Expression
        match kind:
            case "param":
                expression = _parse_parameter_predicate(pred, aggregate, target_class, condition_config, context)
            case "class":
                class_id = _require_non_empty_str(pred, "target_class", context)
                if class_id not in classes:
                    raise ConfigParseError(f"Неизвестный класс {class_id!r} у {context}")
                expression = ClassPredicate(classes[class_id])
            case "process":
                link = _require_non_empty_str(pred, "link", context)
                field = _require_non_empty_str(pred, "field", context)
                if field not in ALLOWED_PROCESS_FIELDS:
                    raise ConfigParseError(f"Некорректное поле {field!r} у {context}")
                operator = _require_non_empty_str(pred, "operator", context)
                if operator not in ("=", "!="):
                    raise ConfigParseError(f"Для {context} доступны сравнения = и !=")
                value = _require_non_empty_str(pred, "value", context)
                if aggregate is None:
                    raise ConfigParseError(f"Для {context} требуется агрегатор")
                comparison = Comparison(condition_config.operators[operator], GroundValue(value, ground_type=STRING))
                expression = ProcessPredicate(link, field, comparison, aggregate)
            case _:
                raise ConfigParseError(f"Неизвестный kind {kind!r} у {context}")

        predicates[pr_id] = expression

    return predicates


def _parse_parameter_predicate(
    pred: Mapping[str, Any],
    aggregate: Aggregate | None,
    target_class: CustomType,
    condition_config: ConditionConfig,
    context: str,
) -> Expression:
    path = _require_non_empty_str(pred, "path", context)
    operator = _require_non_empty_str(pred, "operator", context)
    parts = path.split(".")
    if not all(parts):
        raise ConfigParseError(f"Некорректный путь к параметру {path!r} у {context}")

    steps: list[tuple[str, Aggregate | None]] = []
    owner: CustomType | None = target_class
    remaining_aggregate = aggregate
    for name in parts[:-1]:
        parameter = owner.parameters.get(name) if owner is not None else None
        parameter_type = parameter.type if parameter is not None else None
        step_aggregate = None

        match parameter_type:
            case CustomType() as reference_type:
                owner = reference_type
            case None if remaining_aggregate is None:
                owner = None
            case ListType(element_type=CustomType()) | None:
                if remaining_aggregate is None:
                    if aggregate is not None:
                        raise ConfigParseError(f"В пути {path!r} можно обойти только один список у {context}")
                    raise ConfigParseError(f"Для пути {path!r} требуется агрегатор у {context}")

                step_aggregate = remaining_aggregate
                remaining_aggregate = None
                owner = parameter_type.element_type if isinstance(parameter_type, ListType) else None
            case _:
                raise ConfigParseError(f"Путь {path!r} должен проходить через объект или список объектов у {context}")

        steps.append((name, step_aggregate))

    last = parts[-1]
    if remaining_aggregate is not None:
        parameter = owner.parameters.get(last) if owner is not None else None
        if parameter is None or not isinstance(parameter.type, ListType):
            raise ConfigParseError(f"Для агрегатора в пути {path!r} требуется список у {context}")
        if operator in ("filled", "satisfies_constraints"):
            raise ConfigParseError(f"Поэлементная проверка списка {path!r} требует оператор сравнения у {context}")

    expression: Expression
    match operator:
        case "filled":
            expression = FilledPredicate(last)
        case "satisfies_constraints":
            expression = SatisfiesConstraints(last)
        case _:
            compare = condition_config.operators.get(operator)
            if compare is None:
                raise ConfigParseError(f"Неизвестный оператор {operator!r} у {context}")

            operand = pred.get("value")
            if operand is None:
                raise ConfigParseError(f"Оператор сравнения {operator!r} требует value у {context}")

            comparison = Comparison(compare, _parse_comparison_operand(operand, context))
            if remaining_aggregate is None:
                expression = ComparisonPredicate(last, comparison)
            else:
                expression = CollectionValuePredicate(last, comparison, remaining_aggregate)

    for name, step_aggregate in reversed(steps):
        if step_aggregate is None:
            expression = ReferencePredicate(name, expression)
        else:
            expression = CollectionPredicate(name, expression, step_aggregate)

    return expression


def _parse_comparison_operand(raw: object, context: str) -> GroundValue:
    match raw:
        case str():
            return GroundValue(raw, ground_type=STRING)
        case int() if not isinstance(raw, bool):
            return GroundValue(raw, ground_type=INTEGER)
        case float() | Decimal():
            return GroundValue(_to_decimal(raw, f"value у {context}"), ground_type=DECIMAL)
        case _:
            raise ConfigParseError(f"Ожидалась строка или число в value у {context}")


def _parse_transitions(
    raw_transitions: list[Any],
    states: Mapping[str, State],
    actions: Mapping[str, Action],
    predicates: Mapping[str, Expression],
    proc_id: str,
) -> list[Transition]:
    transitions: list[Transition] = []
    for idx, tr in enumerate(raw_transitions):
        if not isinstance(tr, Mapping):
            raise ConfigParseError(f"Переход #{idx} в процессе {proc_id!r} должен быть отображением")
        _check_allowed_keys(
            tr,
            {"from", "to", "action", "condition", "on_event", "source_link", "emit"},
            f"перехода #{idx} процесса {proc_id!r}",
        )
        from_id = _require_non_empty_str(tr, "from", f"перехода #{idx} процесса {proc_id!r}")
        to_id = _require_non_empty_str(tr, "to", f"перехода #{idx} процесса {proc_id!r}")
        if from_id not in states or to_id not in states:
            raise ConfigParseError(
                f"Переход {from_id!r} -> {to_id!r} в процессе {proc_id!r} ссылается на неизвестное состояние"
            )

        raw_action = tr.get("action")
        raw_on_event = tr.get("on_event")
        if (raw_action is None) == (raw_on_event is None):
            raise ConfigParseError(
                f"Переход {from_id!r} -> {to_id!r} в процессе {proc_id!r} должен указывать ровно один триггер: action или on_event"
            )

        act_obj: Action | None = None
        if raw_action is not None:
            if not isinstance(raw_action, str) or raw_action not in actions:
                raise ConfigParseError(
                    f"Переход ссылается на неизвестное действие {raw_action!r} в процессе {proc_id!r}"
                )
            act_obj = actions[raw_action]

        on_event_str: str | None = None
        if raw_on_event is not None:
            if not isinstance(raw_on_event, str) or not raw_on_event:
                raise ConfigParseError(f"Некорректный on_event в процессе {proc_id!r}: {raw_on_event!r}")
            on_event_str = raw_on_event

        source_link = tr.get("source_link")
        if source_link is not None and (not isinstance(source_link, str) or not source_link):
            raise ConfigParseError(f"Некорректный source_link в процессе {proc_id!r}: {source_link!r}")

        if (on_event_str is None) != (source_link is None):
            raise ConfigParseError(f"Для перехода по событию требуются on_event и source_link у {proc_id!r}")

        condition = _parse_condition_dnf(tr.get("condition"), predicates, proc_id)

        raw_emits = _require_list_or_empty(tr, "emit", f"emit перехода процесса {proc_id!r}")
        emits: list[EmitRule] = []
        for emit_item in raw_emits:
            if not isinstance(emit_item, Mapping):
                raise ConfigParseError(f"Элемент emit в процессе {proc_id!r} должен быть отображением")
            _check_allowed_keys(emit_item, {"event", "to_link"}, f"emit перехода процесса {proc_id!r}")
            emits.append(
                EmitRule(
                    event=_require_non_empty_str(emit_item, "event", f"emit процесса {proc_id!r}"),
                    to_link=_require_non_empty_str(emit_item, "to_link", f"emit процесса {proc_id!r}"),
                )
            )

        transitions.append(
            Transition(
                from_state=states[from_id],
                to_state=states[to_id],
                action=act_obj,
                condition=condition,
                on_event=on_event_str,
                source_link=source_link,
                emit=tuple(emits),
            )
        )
    return transitions


def _parse_condition_dnf(
    raw_cond: Any,
    predicates: Mapping[str, Expression],
    proc_id: str,
) -> Expression:
    if raw_cond is None or raw_cond == []:
        return Always()
    if not isinstance(raw_cond, list):
        raise ConfigParseError(f"Условие ДНФ в процессе {proc_id!r} должно быть списком дизъюнктов")

    clauses: list[Expression] = []
    for clause in raw_cond:
        if not isinstance(clause, list) or len(clause) == 0:
            raise ConfigParseError(
                f"Дизъюнкт ДНФ в процессе {proc_id!r} должен быть непустым списком литералов"
            )
        literals: list[Expression] = []
        for lit in clause:
            if not isinstance(lit, Mapping):
                raise ConfigParseError(f"Литерал ДНФ в процессе {proc_id!r} должен быть отображением")
            _check_allowed_keys(lit, {"predicate", "negated"}, f"литерала ДНФ в {proc_id!r}")
            pred_id = _require_non_empty_str(lit, "predicate", f"литерала ДНФ в {proc_id!r}")
            if pred_id not in predicates:
                raise ConfigParseError(f"Неизвестный предикат {pred_id!r} в процессе {proc_id!r}")
            negated = _require_bool_or_default(lit, "negated", False, f"negated литерала {pred_id!r}")
            predicate = predicates[pred_id]
            literals.append(Not(predicate) if negated else predicate)

        clauses.append(And(*literals))

    return Or(*clauses)


# --- Вспомогательные проверки и приведения типов ---


def _check_allowed_keys(mapping: Mapping[str, Any], allowed: set[str], ctx: str) -> None:
    unknown = set(mapping.keys()) - allowed
    if unknown:
        raise ConfigParseError(f"Неизвестные поля у {ctx}: {sorted(str(k) for k in unknown)}")


def _require_non_empty_str(mapping: Mapping[str, Any], key: str, context: str) -> str:
    if key not in mapping or not isinstance(mapping[key], str) or not mapping[key]:
        raise ConfigParseError(f"Отсутствует или пусто обязательное строковое поле {key!r} у {context}")
    return mapping[key]


def _require_list_or_empty(mapping: Mapping[str, Any], key: str, context: str) -> list[Any]:
    if key not in mapping or mapping[key] is None:
        return []
    if not isinstance(mapping[key], list):
        raise ConfigParseError(f"Поле {key!r} у {context} должно быть списком")
    return mapping[key]


def _require_str_set(raw: Any, context: str) -> frozenset[str]:
    if raw is None:
        return frozenset()
    if not isinstance(raw, list) or not all(isinstance(item, str) and item for item in raw):
        raise ConfigParseError(f"Поле {context} должно быть списком непустых строк")
    return frozenset(raw)


def _require_bool_or_default(mapping: Mapping[str, Any], key: str, default: bool, context: str) -> bool:
    if key not in mapping or mapping[key] is None:
        return default
    if not isinstance(mapping[key], bool):
        raise ConfigParseError(f"Поле {context} должно быть булевым значением, получено {mapping[key]!r}")
    return mapping[key]


def _to_int(raw: Any, ctx: str) -> int:
    if isinstance(raw, bool) or not isinstance(raw, int):
        raise ConfigParseError(f"Ожидалось целое число для {ctx}, получено {raw!r}")
    return raw


def _to_decimal(raw: Any, ctx: str) -> Decimal:
    if isinstance(raw, bool) or not isinstance(raw, (int, float, str, Decimal)):
        raise ConfigParseError(f"Ожидалось число для {ctx}, получено {raw!r}")
    try:
        dec = raw if isinstance(raw, Decimal) else Decimal(str(raw))
    except InvalidOperation as exc:
        raise ConfigParseError(f"Некорректное десятичное число {raw!r} для {ctx}") from exc
    if not dec.is_finite():
        raise ConfigParseError(f"Бесконечность и NaN недопустимы для {ctx}")
    return dec


def _to_number(raw: Any, param_type: Type, ctx: str) -> int | Decimal:
    if param_type is INTEGER:
        return _to_int(raw, ctx)
    if param_type is DECIMAL:
        return _to_decimal(raw, ctx)
    raise ConfigParseError(f"Числовая граница {ctx} не применима к типу {param_type.id}")
