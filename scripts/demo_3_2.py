"""Демонстрация пяти записей учебного журнала ТО ИВЛ."""

import argparse
from decimal import Decimal
from pathlib import Path

from fsm_workflow_engine.audit import LogEntry
from fsm_workflow_engine.services import WorkflowSession

CONFIG = Path(__file__).resolve().parents[1] / "configs" / "medtech_ivl_tor.yaml"


def expect(entry: LogEntry, result: str = "accepted") -> LogEntry:
    if entry.result != result:
        raise RuntimeError(f"{entry.command}: ожидали {result}, получили {entry.result} ({entry.reason})")
    return entry


class JournalRow:
    def __init__(self, session, number, date, kind, engineer, reviewer):
        self.session = session
        self.metadata = {"record": number, "date": date, "service_kind": kind}
        self.engineer = engineer
        self.reviewer = reviewer

    def action(self, object_id, action_id, *, result="accepted", **notes):
        user = self.reviewer if action_id in {"accept_work", "reject_work"} else self.engineer
        entry = self.session.run_action(user, object_id, action_id, metadata=self.metadata | notes)
        expect(entry, result)

    def reading(self, object_id, parameter_id, value):
        entry = expect(self.session.update_parameter(
            self.engineer, object_id, parameter_id, Decimal(value), metadata=self.metadata,
        ))
        change = entry.to_dict()["parameter_changes"][parameter_id]
        print(f"  {object_id}.{parameter_id}  {change['before']} → {change['after']}")


def run_demo(audit_path: Path) -> None:
    session = WorkflowSession.from_yaml(CONFIG, audit_log_path=audit_path)
    for object_id in ("ivl-4012", "dk-11", "bp-04", "ivl-5108", "dk-25", "bp-19", "ivl-4087", "dk-18-bad", "bp-08"):
        expect(session.start_process("gromov", object_id))

    february = JournalRow(session, "1", "2026-02-12", "Периодическое ТО (ТО-1)", "gromov", "lebedeva")
    february.action("ivl-4012", "start_to")
    february.action("dk-11", "calibrate")
    february.action("bp-04", "test_ok")
    february.action("ivl-4012", "submit_work", work="Отклонение подачи объёма 4,2%, погрешность ДК-11 1,2%, ёмкость БП-04 92%", parts="Бактериальный фильтр — 1 шт.")
    february.action("ivl-4012", "accept_work", decision="Допущен к эксплуатации")
    print("1. ИВЛ-4012 — плановое ТО принято")

    may = JournalRow(session, "2", "2026-05-04", "Контроль технического состояния", "gromov", "karpov")
    may.action("ivl-5108", "start_to")
    may.reading("dk-25", "error_pct", "1.8")
    may.action("dk-25", "calibrate")
    may.action("bp-19", "test_ok", result="rejected", work="Ёмкость АКБ 58%, ниже 80%")
    may.action("ivl-5108", "submit_work", work="Отклонение подачи объёма 8,5%, датчик в норме, АКБ требует замены")
    may.action("ivl-5108", "accept_work", result="rejected", comment="Требуется замена АКБ")
    may.action("ivl-5108", "reject_work", comment="Заменить аккумуляторный модуль")
    may.reading("bp-19", "capacity_pct", "96")
    may.action("bp-19", "test_ok")
    may.action("dk-25", "calibrate")
    may.action("ivl-5108", "submit_work", work="Замена и зарядка АКБ, проверка автономной работы",
               parts="Аккумуляторный модуль БП-19 — 1 шт.")
    may.action("ivl-5108", "accept_work", decision="Автономная работа в норме, допущен к эксплуатации")
    print("2. ИВЛ-5108 принят после замены АКБ и проверки ёмкости 96%")

    july = JournalRow(session, "3", "2026-07-19", "Периодическое ТО (ТО-2)", "titov", "sokolova")
    july.action("ivl-4087", "start_to")
    july.action("bp-08", "test_ok")
    july.action("dk-18-bad", "calibrate", result="rejected", work="Погрешность датчика 6.4%, выше 3%")
    print("3. ИВЛ-4087 — первая калибровка отклонена, записываем замер того же датчика")
    july.reading("dk-18-bad", "error_pct", "1.1")
    july.action("dk-18-bad", "calibrate", work="Заменили ячейку, повторная калибровка прошла")
    july.action("ivl-4087", "submit_work", work="Отклонение подачи объёма 5,1%, ёмкость БП-08 89%, датчик откалиброван", parts="Электрохимическая ячейка ДК-18 — 1 шт.")
    july.action("ivl-4087", "accept_work", decision="Допущен после калибровки")
    print("  ИВЛ-4087 принят без подмены датчика")

    september = JournalRow(session, "4", "2026-09-14", "Внеплановое ТО (текущий ремонт)", "gromov", "lebedeva")
    print("4. ИВЛ-4012 — повторный цикл за год, начатый событием сбоя датчика")
    september.action("dk-11", "report_fault")
    september.reading("ivl-4012", "volume_deviation_pct", "12.4")
    september.action("dk-11", "take_to_calibration")
    september.reading("dk-11", "error_pct", "4.8")
    september.action("dk-11", "calibrate", result="rejected")
    september.reading("dk-11", "error_pct", "1.4")
    september.action("dk-11", "calibrate")
    september.action("ivl-4012", "submit_work")
    september.action("ivl-4012", "accept_work", result="rejected", comment="Отклонение объёма выше 10%")
    september.action("ivl-4012", "reject_work", comment="Проверить клапан выдоха")
    september.reading("ivl-4012", "volume_deviation_pct", "3.8")
    september.reading("bp-04", "capacity_pct", "88")
    september.action("dk-11", "calibrate")
    september.action("bp-04", "test_ok")
    september.action("ivl-4012", "submit_work", work="Чистка клапана выдоха", parts="Мембрана клапана выдоха — 1 шт.")
    september.action("ivl-4012", "accept_work", decision="Допущен после доработки")
    print("  ИВЛ-4012 снова в эксплуатации")

    november = JournalRow(session, "5", "2026-11-03", "Периодическое ТО (ТО-1)", "titov", "karpov")
    november.action("ivl-5108", "start_to")
    november.reading("ivl-5108", "volume_deviation_pct", "7.0")
    november.reading("dk-25", "error_pct", "1.5")
    november.reading("bp-19", "capacity_pct", "91")
    november.action("dk-25", "calibrate")
    november.action("bp-19", "test_ok")
    november.action("ivl-5108", "submit_work", work="Проверены подача объёма, датчик и АКБ. Дефектов нет",
                    parts="Не менялись")
    november.action("ivl-5108", "accept_work", decision="Изделие исправно, допущено к эксплуатации")
    print("5. ИВЛ-5108 прошёл повторное плановое ТО")
    print(f"Записей аудита текущего прогона: {len(session.entries)}. Файл — {audit_path}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--audit-log", type=Path, default=Path("medtech-demo.jsonl"), help="Путь к JSONL-журналу")
    run_demo(parser.parse_args().audit_log)


if __name__ == "__main__":
    main()
