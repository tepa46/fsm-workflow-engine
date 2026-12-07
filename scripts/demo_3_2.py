"""Демонстрация выбранных записей учебного журнала ТО ИВЛ."""

import argparse
from decimal import Decimal
from pathlib import Path

from fsm_workflow_engine.audit import LogEntry
from fsm_workflow_engine.services import WorkflowSession

CONFIG = Path(__file__).resolve().parents[1] / "configs" / "medtech_ivl_tor.yaml"
ENGINEER = "sokolov"
REVIEWER = "morozova"


def expect(entry: LogEntry, result: str = "accepted") -> LogEntry:
    if entry.result != result:
        raise RuntimeError(f"{entry.command}: ожидали {result}, получили {entry.result} ({entry.reason})")
    return entry


def run_demo(audit_path: Path) -> None:
    session = WorkflowSession.from_yaml(CONFIG, audit_log_path=audit_path)
    for object_id in ("ivl-4012", "dk-11", "bp-04", "ivl-5108", "dk-25", "bp-19-bad", "ivl-4087", "dk-18-bad", "bp-09"):
        expect(session.start_process(ENGINEER, object_id))

    def row(number: str, date: str, kind: str):
        def action(object_id, action_id, *, user=ENGINEER, result="accepted", **notes):
            metadata = {"record": number, "date": date, "service_kind": kind, **notes}
            return expect(session.run_action(user, object_id, action_id, metadata=metadata), result)

        return action

    def reading(object_id: str, parameter_id: str, value: str) -> None:
        entry = expect(session.update_parameter(ENGINEER, object_id, parameter_id, Decimal(value)))
        change = entry.to_dict()["parameter_changes"][parameter_id]
        print(f"  {object_id}.{parameter_id}  {change['before']} → {change['after']}")

    february = row("1", "2026-02-12", "Периодическое ТО (ТО-1)")
    february("ivl-4012", "start_to")
    february("dk-11", "calibrate")
    february("bp-04", "test_ok")
    february("ivl-4012", "submit_work", work="Проверены контур, датчик и АКБ", parts="Бактериальный фильтр")
    february("ivl-4012", "accept_work", user=REVIEWER, decision="Допущен к эксплуатации")
    print("1. ИВЛ-4012 — плановое ТО принято")

    may = row("2", "2026-05-04", "Контроль технического состояния")
    may("ivl-5108", "start_to")
    reading("dk-25", "error_pct", "1.8")
    may("dk-25", "calibrate")
    may("bp-19-bad", "test_ok", result="rejected", work="Ёмкость АКБ 58%, ниже 80%")
    may("ivl-5108", "submit_work", work="Проверены контур, датчик и АКБ")
    may("ivl-5108", "accept_work", user=REVIEWER, result="rejected", comment="Требуется замена АКБ")
    print("2. ИВЛ-5108 — показан отказ в приёмке из-за АКБ 58%")

    july = row("3", "2026-07-19", "Периодическое ТО (ТО-2)")
    july("ivl-4087", "start_to")
    july("bp-09", "test_ok")
    july("dk-18-bad", "calibrate", result="rejected", work="Погрешность датчика 6.4%, выше 3%")
    print("3. ИВЛ-4087 — первая калибровка отклонена, записываем замер того же датчика")
    reading("dk-18-bad", "error_pct", "1.1")
    july("dk-18-bad", "calibrate", work="Заменили ячейку, повторная калибровка прошла")
    july("ivl-4087", "submit_work", parts="Электрохимическая ячейка ДК-18")
    july("ivl-4087", "accept_work", user=REVIEWER, decision="Допущен после калибровки")
    print("  ИВЛ-4087 принят без подмены датчика")

    september = row("4", "2026-09-14", "Внеплановое ТО (текущий ремонт)")
    print("4. ИВЛ-4012 — повторный цикл за год, начатый событием сбоя датчика")
    september("dk-11", "report_fault")
    reading("ivl-4012", "volume_deviation_pct", "12.4")
    september("dk-11", "take_to_calibration")
    reading("dk-11", "error_pct", "4.8")
    september("dk-11", "calibrate", result="rejected")
    reading("dk-11", "error_pct", "1.4")
    september("dk-11", "calibrate")
    september("ivl-4012", "submit_work")
    september("ivl-4012", "accept_work", user=REVIEWER, result="rejected", comment="Отклонение объёма выше 10%")
    september("ivl-4012", "reject_work", user=REVIEWER, comment="Проверить клапан выдоха")
    reading("ivl-4012", "volume_deviation_pct", "3.8")
    reading("bp-04", "capacity_pct", "88")
    september("dk-11", "calibrate")
    september("bp-04", "test_ok")
    september("ivl-4012", "submit_work", work="Чистка клапана выдоха", parts="Мембрана клапана выдоха")
    september("ivl-4012", "accept_work", user=REVIEWER, decision="Допущен после доработки")
    print("  ИВЛ-4012 снова в эксплуатации")
    print(f"Записей аудита текущего прогона: {len(session.entries)}. Файл — {audit_path}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--audit-log", type=Path, default=Path("medtech-demo.jsonl"), help="Путь к JSONL-журналу")
    run_demo(parser.parse_args().audit_log)


if __name__ == "__main__":
    main()
