from pathlib import Path

from fsm_workflow_engine.domain.objects import ObjectId
from fsm_workflow_engine.services import WorkflowSession

CONFIG_PATH = Path(__file__).resolve().parent.parent / "configs" / "medtech_ivl_tor.yaml"


def _state(session: WorkflowSession, obj_id: str) -> str | None:
    return session.describe_object(ObjectId(obj_id)).state_id


def test_record1_and_record4_cyclic_maintenance_of_stationary_ivl_4012() -> None:
    session = WorkflowSession.from_yaml(CONFIG_PATH)

    assert session.start_process("sokolov", ObjectId("ivl-4012")).result == "accepted"
    assert session.start_process("sokolov", ObjectId("dk-11")).result == "accepted"
    assert session.start_process("sokolov", ObjectId("bp-04")).result == "accepted"

    assert session.run_action("sokolov", ObjectId("ivl-4012"), "start_to").result == "accepted"
    assert _state(session, "ivl-4012") == "maintenance"
    assert _state(session, "dk-11") == "calibration"
    assert _state(session, "bp-04") == "service"

    assert session.run_action("sokolov", ObjectId("dk-11"), "calibrate").result == "accepted"
    assert session.run_action("sokolov", ObjectId("bp-04"), "test_ok").result == "accepted"

    assert session.run_action("sokolov", ObjectId("ivl-4012"), "submit_work").result == "accepted"
    assert session.run_action("morozova", ObjectId("ivl-4012"), "accept_work").result == "accepted"
    assert _state(session, "ivl-4012") == "operating"

    assert session.run_action("sokolov", ObjectId("dk-11"), "report_fault").result == "accepted"
    assert _state(session, "dk-11") == "fault"
    assert _state(session, "ivl-4012") == "maintenance"

    assert session.run_action("sokolov", ObjectId("dk-11"), "take_to_calibration").result == "accepted"
    assert session.run_action("sokolov", ObjectId("dk-11"), "calibrate").result == "accepted"
    assert session.run_action("sokolov", ObjectId("ivl-4012"), "submit_work").result == "accepted"
    assert session.run_action("morozova", ObjectId("ivl-4012"), "accept_work").result == "accepted"
    assert _state(session, "ivl-4012") == "operating"

    event_entries = [e for e in session.entries if e.entry_type == "event"]
    assert len(event_entries) == 3


def test_record2_portable_ventilator_tolerance_and_battery_defect() -> None:
    session = WorkflowSession.from_yaml(CONFIG_PATH)

    assert session.start_process("sokolov", ObjectId("ivl-5108")).result == "accepted"
    assert session.start_process("sokolov", ObjectId("dk-25")).result == "accepted"
    assert session.start_process("sokolov", ObjectId("bp-19-bad")).result == "accepted"

    assert session.run_action("sokolov", ObjectId("ivl-5108"), "start_to").result == "accepted"
    assert session.run_action("sokolov", ObjectId("dk-25"), "calibrate").result == "accepted"

    res_bad_bat = session.run_action("sokolov", ObjectId("bp-19-bad"), "test_ok")
    assert res_bad_bat.result == "rejected"

    assert session.run_action("sokolov", ObjectId("ivl-5108"), "submit_work").result == "accepted"
    res_reject_accept = session.run_action("morozova", ObjectId("ivl-5108"), "accept_work")
    assert res_reject_accept.result == "rejected"


def test_record3_stationary_ventilator_sensor_defect_rejection() -> None:
    session = WorkflowSession.from_yaml(CONFIG_PATH)

    assert session.start_process("sokolov", ObjectId("ivl-4087")).result == "accepted"
    assert session.start_process("sokolov", ObjectId("dk-18-bad")).result == "accepted"
    assert session.start_process("sokolov", ObjectId("bp-09")).result == "accepted"

    assert session.run_action("sokolov", ObjectId("ivl-4087"), "start_to").result == "accepted"
    assert session.run_action("sokolov", ObjectId("bp-09"), "test_ok").result == "accepted"

    res_bad_dk = session.run_action("sokolov", ObjectId("dk-18-bad"), "calibrate")
    assert res_bad_dk.result == "rejected"

    assert session.run_action("sokolov", ObjectId("ivl-4087"), "submit_work").result == "accepted"
    res_rework = session.run_action("morozova", ObjectId("ivl-4087"), "reject_work")
    assert res_rework.result == "accepted"
    assert _state(session, "ivl-4087") == "maintenance"
    assert _state(session, "bp-09") == "service"