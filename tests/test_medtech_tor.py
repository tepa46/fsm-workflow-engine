import json
import subprocess
import sys
from decimal import Decimal
from pathlib import Path

import pytest

from fsm_workflow_engine.cli import main
from fsm_workflow_engine.domain.objects import ObjectId
from fsm_workflow_engine.services import WorkflowSession

CONFIG_PATH = Path(__file__).resolve().parent.parent / "configs" / "medtech_ivl_tor.yaml"


def _state(session: WorkflowSession, obj_id: str) -> str | None:
    return session.describe_object(ObjectId(obj_id)).state_id


def test_record1_and_record4_cyclic_maintenance_of_stationary_ivl_4012() -> None:
    session = WorkflowSession.from_yaml(CONFIG_PATH)

    assert session.start_process("gromov", ObjectId("ivl-4012")).result == "accepted"
    assert session.start_process("gromov", ObjectId("dk-11")).result == "accepted"
    assert session.start_process("gromov", ObjectId("bp-04")).result == "accepted"

    assert session.run_action("gromov", ObjectId("ivl-4012"), "start_to").result == "accepted"
    assert _state(session, "ivl-4012") == "maintenance"
    assert _state(session, "dk-11") == "calibration"
    assert _state(session, "bp-04") == "service"

    assert session.run_action("gromov", ObjectId("dk-11"), "calibrate").result == "accepted"
    assert session.run_action("gromov", ObjectId("bp-04"), "test_ok").result == "accepted"

    assert session.run_action("gromov", ObjectId("ivl-4012"), "submit_work").result == "accepted"
    assert session.run_action("lebedeva", ObjectId("ivl-4012"), "accept_work").result == "accepted"
    assert _state(session, "ivl-4012") == "operating"

    assert session.run_action("gromov", ObjectId("dk-11"), "report_fault").result == "accepted"
    assert _state(session, "dk-11") == "fault"
    assert _state(session, "ivl-4012") == "maintenance"

    assert session.run_action("gromov", ObjectId("dk-11"), "take_to_calibration").result == "accepted"
    assert session.run_action("gromov", ObjectId("dk-11"), "calibrate").result == "accepted"
    assert session.run_action("gromov", ObjectId("ivl-4012"), "submit_work").result == "accepted"
    assert session.run_action("lebedeva", ObjectId("ivl-4012"), "accept_work").result == "accepted"
    assert _state(session, "ivl-4012") == "operating"

    event_entries = [e for e in session.entries if e.entry_type == "event"]
    assert len(event_entries) == 3


def test_record2_portable_ventilator_tolerance_and_battery_defect() -> None:
    session = WorkflowSession.from_yaml(CONFIG_PATH)

    assert session.start_process("gromov", ObjectId("ivl-5108")).result == "accepted"
    assert session.start_process("gromov", ObjectId("dk-25")).result == "accepted"
    assert session.start_process("gromov", ObjectId("bp-19")).result == "accepted"

    assert session.run_action("gromov", ObjectId("ivl-5108"), "start_to").result == "accepted"
    assert session.run_action("gromov", ObjectId("dk-25"), "calibrate").result == "accepted"

    res_bad_bat = session.run_action("gromov", ObjectId("bp-19"), "test_ok")
    assert res_bad_bat.result == "rejected"

    assert session.run_action("gromov", ObjectId("ivl-5108"), "submit_work").result == "accepted"
    res_reject_accept = session.run_action("lebedeva", ObjectId("ivl-5108"), "accept_work")
    assert res_reject_accept.result == "rejected"


def test_record3_stationary_ventilator_sensor_defect_rejection() -> None:
    session = WorkflowSession.from_yaml(CONFIG_PATH)

    assert session.start_process("gromov", ObjectId("ivl-4087")).result == "accepted"
    assert session.start_process("gromov", ObjectId("dk-18-bad")).result == "accepted"
    assert session.start_process("gromov", ObjectId("bp-08")).result == "accepted"

    assert session.run_action("gromov", ObjectId("ivl-4087"), "start_to").result == "accepted"
    assert session.run_action("gromov", ObjectId("bp-08"), "test_ok").result == "accepted"

    res_bad_dk = session.run_action("gromov", ObjectId("dk-18-bad"), "calibrate")
    assert res_bad_dk.result == "rejected"

    assert session.run_action("gromov", ObjectId("ivl-4087"), "submit_work").result == "accepted"
    res_rework = session.run_action("lebedeva", ObjectId("ivl-4087"), "reject_work")
    assert res_rework.result == "accepted"
    assert _state(session, "ivl-4087") == "maintenance"
    assert _state(session, "bp-08") == "service"


def test_same_sensor_can_be_recalibrated_after_measurement_update(tmp_path):
    audit_path = tmp_path / "tor.jsonl"
    session = WorkflowSession.from_yaml(CONFIG_PATH, audit_log_path=audit_path)
    engineer = "gromov"
    device = ObjectId("ivl-4087")
    sensor = ObjectId("dk-18-bad")
    battery = ObjectId("bp-08")

    for object_id in (device, sensor, battery):
        assert session.start_process(engineer, object_id).result == "accepted"

    assert session.run_action(engineer, device, "start_to").result == "accepted"
    assert session.run_action(engineer, battery, "test_ok").result == "accepted"
    assert session.describe_object(sensor).values["error_pct"] == "6.4"
    assert session.run_action(engineer, sensor, "calibrate").result == "rejected"

    update = session.update_parameter(engineer, sensor, "error_pct", Decimal("1.1"))
    assert update.result == "accepted"
    assert session.describe_object(sensor).values["error_pct"] == "1.1"
    assert _state(session, sensor) == "calibration"

    assert session.run_action(engineer, sensor, "calibrate").result == "accepted"
    assert session.run_action(engineer, device, "submit_work").result == "accepted"
    assert session.run_action("lebedeva", device, "accept_work").result == "accepted"
    assert _state(session, device) == "operating"

    entries = [json.loads(line) for line in audit_path.read_text(encoding="utf-8").splitlines()]
    saved_update = next(entry for entry in entries if entry["id"] == update.id)
    assert saved_update["object_id"] == sensor
    assert saved_update["parameter_changes"] == {"error_pct": {"before": "6.4", "after": "1.1"}}


@pytest.mark.parametrize(
    ("user", "object_id", "parameter", "value", "expected"),
    [
        ("lebedeva", "dk-18-bad", "error_pct", 1.1, "rejected"),
        ("unknown", "dk-18-bad", "error_pct", 1.1, "rejected"),
        ("gromov", "unknown", "error_pct", 1.1, "rejected"),
        ("gromov", "dk-18-bad", "unknown", 1.1, "error"),
        ("gromov", "dk-18-bad", "error_pct", "invalid", "error"),
        ("gromov", "dk-18-bad", "error_pct", True, "error"),
        ("gromov", "dk-18-bad", "error_pct", Decimal("NaN"), "error"),
        ("gromov", "ivl-4087", "oxygen_sensors", [], "error"),
    ],
)
def test_invalid_or_disallowed_update_preserves_runtime_objects(user, object_id, parameter, value, expected):
    session = WorkflowSession.from_yaml(CONFIG_PATH)
    for oid in ("ivl-4087", "dk-18-bad", "bp-08"):
        session.start_process("gromov", oid)
    session.run_action("gromov", "ivl-4087", "start_to")
    objects_before, instances_before = session.objects, session.instances

    result = session.update_parameter(user, object_id, parameter, value)

    assert result.result == expected
    assert result.reason
    assert result.parameter_changes is None
    assert session.objects == objects_before
    assert session.instances == instances_before
    assert session.entries[-1] is result


def test_out_of_tolerance_measurement_is_recorded_but_disallows_transition():
    session = WorkflowSession.from_yaml(CONFIG_PATH)
    for oid in ("ivl-4012", "dk-11", "bp-04"):
        session.start_process("gromov", oid)
    session.run_action("gromov", "ivl-4012", "start_to")
    old_objects = session.objects
    update = session.update_parameter("gromov", "dk-11", "error_pct", Decimal("4.80"))

    assert update.result == "accepted"
    assert update.to_dict()["parameter_changes"] == {"error_pct": {"before": "1.2", "after": "4.80"}}
    assert session.run_action("gromov", "dk-11", "calibrate").result == "rejected"
    assert old_objects[ObjectId("dk-11")].value["error_pct"].value == Decimal("1.2")
    session.reset()
    assert session.describe_object("dk-11").values["error_pct"] == "1.2"


def test_cli_updates_reading_and_preserves_audit_metadata(tmp_path, capsys):
    audit_path = tmp_path / "cli.jsonl"
    assert main([
        "--config", str(CONFIG_PATH), "--audit-log", str(audit_path), "run",
        "start:gromov:ivl-4087", "start:gromov:dk-18-bad", "start:gromov:bp-08",
        'act-meta:gromov:ivl-4087:start_to:{"date":"2026-07-19"}',
        "update:gromov:dk-18-bad:error_pct:1.100",
        "act:gromov:dk-18-bad:calibrate",
    ]) == 0
    output = json.loads(capsys.readouterr().out)
    assert output["steps"][-1]["result"] == "accepted"
    assert output["steps"][-2]["parameter_changes"] == {"error_pct": {"before": "6.4", "after": "1.100"}}
    entries = [json.loads(line) for line in audit_path.read_text(encoding="utf-8").splitlines()]
    assert entries[3]["metadata"] == {"date": "2026-07-19"}
    assert entries[-2]["parameter_changes"] == output["steps"][-2]["parameter_changes"]


def test_demo_audit_contains_maintenance_cycles_and_repaired_sensor(tmp_path):
    demo = CONFIG_PATH.parents[1] / "scripts" / "demo_3_2.py"
    audit_path = tmp_path / "demo.jsonl"
    subprocess.run([sys.executable, str(demo), "--audit-log", str(audit_path)], check=True)
    entries = [json.loads(line) for line in audit_path.read_text(encoding="utf-8").splitlines()]

    acceptances = [entry for entry in entries if (entry["command"] or {}).get("action") == "accept_work"]
    assert [
        (entry["object_id"], entry["result"], entry["metadata"]["record"])
        for entry in acceptances
    ] == [
        ("ivl-4012", "accepted", "1"),
        ("ivl-5108", "rejected", "2"),
        ("ivl-5108", "accepted", "2"),
        ("ivl-4087", "accepted", "3"),
        ("ivl-4012", "rejected", "4"),
        ("ivl-4012", "accepted", "4"),
        ("ivl-5108", "accepted", "5"),
    ]
    sensor_entries = [entry for entry in entries if entry["object_id"] == "dk-18-bad"]
    rejected_calibration, update, accepted_calibration = sensor_entries[-3:]
    assert rejected_calibration["result"] == "rejected"
    assert update["parameter_changes"] == {"error_pct": {"before": "6.4", "after": "1.1"}}
    assert accepted_calibration["result"] == "accepted"
    fault_event = next(entry for entry in entries if entry["event_name"] == "unit_fault")
    assert fault_event["state_after"] == "maintenance"
    fault_command = next(entry for entry in entries if entry["id"] == fault_event["caused_by"])
    assert fault_command["object_id"] == "dk-11"

    expected_signatures = [
        ("2026-02-12", "gromov", "lebedeva"),
        ("2026-05-04", "gromov", "karpov"),
        ("2026-07-19", "titov", "sokolova"),
        ("2026-09-14", "gromov", "lebedeva"),
        ("2026-11-03", "titov", "karpov"),
    ]
    for number, (date, engineer, reviewer) in enumerate(expected_signatures, start=1):
        row = [e for e in entries if (e.get("metadata") or {}).get("record") == str(number)]
        assert all(e["metadata"]["date"] == date and e["metadata"]["service_kind"] for e in row)
        submissions = [e for e in row if e["command"].get("action") == "submit_work"]
        assert submissions[-1]["user"] == engineer
        assert submissions[-1]["metadata"]["parts"]
        assert row[-1]["user"] == reviewer
        assert row[-1]["state_after"] == "operating"
        assert row[-1]["metadata"]["decision"]

    changes = {(e["metadata"]["record"], e["object_id"]): e["parameter_changes"]
               for e in entries if e.get("parameter_changes")}
    assert changes["2", "bp-19"]["capacity_pct"] == {"before": "58.0", "after": "96"}
    assert changes["5", "bp-19"]["capacity_pct"] == {"before": "96", "after": "91"}
    assert changes["5", "dk-25"]["error_pct"]["after"] == "1.5"
    assert changes["5", "ivl-5108"]["volume_deviation_pct"]["after"] == "7.0"
    assert all(e["result"] == "accepted" for e in entries if e["entry_type"] == "event")


@pytest.mark.parametrize(("device", "sensor", "battery", "result"), [
    ("ivl-4012", "dk-11", "bp-04", "rejected"),
    ("ivl-5108", "dk-25", "bp-19", "accepted"),
])
def test_subtype_volume_limit_at_twelve_percent(device, sensor, battery, result):
    session = WorkflowSession.from_yaml(CONFIG_PATH)
    for oid in (device, sensor, battery):
        assert session.start_process("gromov", oid).result == "accepted"
    assert session.run_action("gromov", device, "start_to").result == "accepted"
    assert session.update_parameter("gromov", device, "volume_deviation_pct", 12).result == "accepted"
    assert session.update_parameter("gromov", battery, "capacity_pct", 96).result == "accepted"
    assert session.run_action("gromov", battery, "test_ok").result == "accepted"
    assert session.run_action("gromov", sensor, "calibrate").result == "accepted"
    assert session.run_action("gromov", device, "submit_work").result == "accepted"
    assert session.run_action("lebedeva", device, "accept_work").result == result
