from __future__ import annotations

import argparse
import json
from decimal import Decimal
from pathlib import Path
import sys

from ..api import WorkflowWebService
from ..parser import ConfigParseError


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="CLI для отладки FSM Workflow Engine")
    parser.add_argument(
        "--config",
        default="configs/sample_config.yaml",
        help="Путь к YAML-конфигурации (по умолчанию: configs/sample_config.yaml)",
    )
    parser.add_argument(
        "--audit-log",
        default=None,
        help="Опциональный путь к JSONL-файлу журнала аудита",
    )

    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("snapshot", help="Показать текущий снимок объектов, пользователей и логов")

    p_object = sub.add_parser("object", help="Показать карточку объекта и доступные действия")
    p_object.add_argument("object_id", help="ID объекта")
    p_object.add_argument("--user", default="ivanov", help="ID пользователя для проверки прав")

    p_start = sub.add_parser("start", help="Запустить процесс для объекта")
    p_start.add_argument("user_id", help="ID пользователя")
    p_start.add_argument("object_id", help="ID объекта")

    p_act = sub.add_parser("act", help="Выполнить действие над объектом")
    p_act.add_argument("user_id", help="ID пользователя")
    p_act.add_argument("object_id", help="ID объекта")
    p_act.add_argument("action_id", help="ID действия")
    p_act.add_argument("--metadata", help="JSON-объект со строковыми значениями для журнала")

    p_update = sub.add_parser("update", help="Обновить скалярный параметр в текущей сессии")
    p_update.add_argument("user_id", help="ID пользователя")
    p_update.add_argument("object_id", help="ID объекта")
    p_update.add_argument("parameter_id", help="ID параметра")
    p_update.add_argument("value", help="Новое значение в формате JSON, включая кавычки для строк")

    p_run = sub.add_parser(
        "run",
        help="Выполнить цепочку шагов в одной сессии",
    )
    p_run.add_argument(
        "--state-out",
        default=None,
        help="Путь для сохранения итогового JSON-снимка сессии",
    )
    p_run.add_argument(
        "steps",
        nargs="+",
        help=(
            "Шаги: start:<user>:<obj>, act:<user>:<obj>:<action>, "
            "act-meta:<user>:<obj>:<action>:<json>, update:<user>:<obj>:<param>:<json>, reset, reload, snapshot"
        ),
    )

    sub.add_parser("reset", help="Сбросить сессию")
    sub.add_parser("reload", help="Перезагрузить YAML-конфигурацию")
    return parser


def _execute_step(svc: WorkflowWebService, step: str, default_config: str) -> object:
    if step == "reset":
        return svc.reset()
    if step == "reload":
        return svc.reload(default_config)
    if step == "snapshot":
        return svc.get_snapshot()

    if step.startswith("start:"):
        parts = step.split(":")
        if len(parts) == 3 and all(parts[1:]):
            _, user_id, object_id = parts
            return svc.start(user_id, object_id)

    if step.startswith("act:"):
        parts = step.split(":", 3)
        if len(parts) == 4 and all(parts[1:]):
            _, user_id, object_id, action_id = parts
            return svc.act(user_id, object_id, action_id)

    if step.startswith("act-meta:"):
        parts = step.split(":", 4)
        if len(parts) == 5 and all(parts[1:]):
            _, user_id, object_id, action_id, raw_metadata = parts
            return svc.act(user_id, object_id, action_id, metadata=_parse_metadata(raw_metadata))

    if step.startswith("update:"):
        parts = step.split(":", 4)
        if len(parts) == 5 and all(parts[1:]):
            _, user_id, object_id, parameter_id, raw_value = parts
            return svc.update_parameter(user_id, object_id, parameter_id, json.loads(raw_value, parse_float=Decimal))

    raise ValueError(f"Некорректный шаг: {step!r}")


def _parse_metadata(raw: str) -> dict[str, str]:
    metadata = json.loads(raw)
    if not isinstance(metadata, dict) or not all(isinstance(value, str) for value in metadata.values()):
        raise ValueError("Метаданные команды должны быть JSON-объектом со строковыми значениями")
    return metadata


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    try:
        svc = WorkflowWebService.from_yaml(args.config, audit_log_path=args.audit_log)
        if args.command == "snapshot":
            out = svc.get_snapshot()
        elif args.command == "object":
            out = {
                "object": svc.describe_object(args.object_id),
                "actions": svc.list_actions(args.user, args.object_id),
            }
        elif args.command == "start":
            out = svc.start(args.user_id, args.object_id)
        elif args.command == "act":
            metadata = _parse_metadata(args.metadata) if args.metadata is not None else None
            out = svc.act(args.user_id, args.object_id, args.action_id, metadata=metadata)
        elif args.command == "update":
            out = svc.update_parameter(
                args.user_id, args.object_id, args.parameter_id, json.loads(args.value, parse_float=Decimal),
            )
        elif args.command == "run":
            results = [_execute_step(svc, step, args.config) for step in args.steps]
            out = {
                "steps": results,
                "snapshot": svc.get_snapshot(),
            }
        elif args.command == "reset":
            out = svc.reset()
        elif args.command == "reload":
            out = svc.reload(args.config)
        else:
            parser.error(f"Неизвестная команда {args.command!r}")
            return 2
    except (ConfigParseError, KeyError, ValueError) as exc:
        print(f"Ошибка: {exc}", file=sys.stderr)
        return 1

    state_out = getattr(args, "state_out", None)
    if state_out:
        Path(state_out).write_text(
            json.dumps(svc.get_snapshot(), ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
