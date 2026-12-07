import asyncio
import json
import sys
from pathlib import Path

import pytest
from textual.containers import ItemGrid, VerticalScroll
from textual.events import Key
from textual.widgets import Button, DataTable, Input, Label, Log, Select, Static

from fsm_workflow_engine.services import WorkflowSession
from fsm_workflow_engine.ui import tui
from fsm_workflow_engine.ui.tui import ActionButton, WorkflowTeaApp


CONFIGS = Path(__file__).resolve().parents[1] / "configs"


def run(scenario):
    loop = asyncio.new_event_loop()
    try:
        loop.run_until_complete(asyncio.wait_for(scenario, timeout=20))
    finally:
        loop.run_until_complete(loop.shutdown_asyncgens())
        loop.close()


def button_for(app, action_id):
    return next(button for button in app.query(ActionButton) if button.action_id == action_id)


async def click_action(app, pilot, action_id):
    button = button_for(app, action_id)
    assert not button.disabled
    assert await pilot.click(f"#{button.id}")
    await pilot.pause(button.active_effect_duration)


async def select(app, pilot, object_id):
    table = app.query_one(DataTable)
    table.focus()
    steps = table.get_row_index(object_id) - table.cursor_row
    if steps:
        await pilot.press(*(["down" if steps > 0 else "up"] * abs(steps)))
        await pilot.pause()
    card = app.query_one("#object-card", Static)
    assert card.content.splitlines()[0] == f"Объект: {object_id}"


def key_burst(app, *keys):
    # Pilot.press waits between keys, so it cannot reproduce queued terminal input.
    driver = app._driver
    assert driver is not None
    for key in keys:
        event = Key(key, key if len(key) == 1 else None)
        event.set_sender(app)
        driver.send_message(event)


@pytest.mark.parametrize(("keys", "started", "selected"), [
    (("down", "s"), "order-express", "order-express"),
    (("down", "down", "s"), "order-over-limit", "order-over-limit"),
    (("s", "down"), "order-1", "order-express"),
])
def test_tui_starts_the_row_selected_at_key_time(keys, started, selected):
    async def scenario():
        session = WorkflowSession.from_yaml(CONFIGS / "3-1-1" / "order_workflow.yaml")
        app = WorkflowTeaApp(session)
        async with app.run_test(size=(80, 24)) as pilot:
            key_burst(app, *keys)
            await pilot.pause()
            assert [(entry.object_id, entry.result) for entry in session.entries] == [(started, "accepted")]
            assert f"Объект: {selected}" in app.query_one("#object-card", Static).content

    run(scenario())


def test_tui_keeps_action_target_when_selection_changes_before_delivery():
    async def scenario():
        session = WorkflowSession.from_yaml(CONFIGS / "3-1-1" / "order_workflow.yaml")
        app = WorkflowTeaApp(session)
        async with app.run_test(size=(80, 24)) as pilot:
            for oid in ("order-1", "order-express"):
                await select(app, pilot, oid)
                await pilot.press("s")
                await pilot.pause()
            await select(app, pilot, "order-1")
            original = button_for(app, "finish")
            await select(app, pilot, "order-express")
            app.post_message(Button.Pressed(original))
            await pilot.pause()
            assert session.describe_object("order-1").state_id == "composition"
            assert session.describe_object("order-express").state_id == "registration"

    run(scenario())


def test_tui_311_selects_startable_order_and_executes_all_roles():
    async def scenario():
        session = WorkflowSession.from_yaml(CONFIGS / "3-1-1" / "order_workflow.yaml")
        app = WorkflowTeaApp(session)
        async with app.run_test(size=(110, 30)) as pilot:
            assert app.query_one(DataTable).cursor_row == app.query_one(DataTable).get_row_index("order-1")
            assert not app.query_one("#btn-start", Button).disabled
            await pilot.press("s")
            await pilot.pause()
            await click_action(app, pilot, "finish")
            assert button_for(app, "agree").disabled
            await pilot.press("u")
            await pilot.pause()
            for state in ("price", "delivery", "payment", "decision"):
                await click_action(app, pilot, "agree")
                assert session.describe_object("order-1").state_id == state
            await pilot.press("u")
            await pilot.pause()
            await click_action(app, pilot, "execute")
            await click_action(app, pilot, "finish")
            assert app.query_one(DataTable).get_cell("order-1", "state") == "Выполнено ✓"
            assert not list(app.query(ActionButton))
            assert all(entry.result == "accepted" for entry in session.entries)

    run(scenario())


def test_tui_shows_progress_and_completes_order_using_only_mouse():
    async def scenario():
        session = WorkflowSession.from_yaml(CONFIGS / "3-1-1" / "order_workflow.yaml")
        app = WorkflowTeaApp(session)
        async with app.run_test(size=(120, 32)) as pilot:
            table = app.query_one(DataTable)
            row = table.get_row_index("order-express")
            assert await pilot.click("#objects-table", offset=(3, row + 1))
            await pilot.pause()
            assert await pilot.click("#btn-start")
            await pilot.pause()
            assert session.describe_object("order-express").state_id == "registration"
            assert "→ Согласование состава" in button_for(app, "finish").label.plain
            await click_action(app, pilot, "finish")
            assert "Регистрация → Согласование состава" in app.query_one("#session-status", Label).content
            assert "Продолжить как Петров" in app.query_one("#btn-next-user", Button).label.plain
            assert not app.query_one("#btn-start", Button).display
            await pilot.resize_terminal(56, 28)
            await pilot.pause()

            async def choose_user(position):
                assert await pilot.click("#btn-user")
                await pilot.pause()
                assert await pilot.click(f"#user-option-{position}")
                await pilot.pause()

            assert await pilot.click("#btn-next-user")
            await pilot.pause()
            assert "→ Согласование цены" in button_for(app, "agree").label.plain
            for state in ("price", "delivery", "payment", "decision"):
                await click_action(app, pilot, "agree")
                assert session.describe_object("order-express").state_id == state
            await choose_user(2)
            await click_action(app, pilot, "execute")
            await click_action(app, pilot, "finish")
            assert table.get_cell("order-express", "state") == "Выполнено ✓"
            assert "Выполнение → Выполнено" in app.query_one("#session-status", Label).content

    run(scenario())


def test_tui_312_refreshes_actions_and_rows_after_related_process_events():
    async def scenario():
        session = WorkflowSession.from_yaml(CONFIGS / "3-1-2" / "interacting_orders.yaml")
        app = WorkflowTeaApp(session)
        async with app.run_test(size=(110, 30)) as pilot:
            await pilot.press("s")
            await pilot.pause()
            assert button_for(app, "submit").disabled

            await pilot.press("u")
            await select(app, pilot, "company-1")
            await pilot.press("s")
            await pilot.pause()
            await click_action(app, pilot, "approve")

            await pilot.press("u")
            await select(app, pilot, "order-1")
            await click_action(app, pilot, "submit")
            assert app.query_one(DataTable).get_cell("order-1", "state") == "Готов к подтверждению"
            assert not button_for(app, "confirm").disabled

            await pilot.press("u")
            await select(app, pilot, "company-1")
            await click_action(app, pilot, "revise")
            assert app.query_one(DataTable).get_cell("order-1", "state") == "Подготовка"
            assert session.entries[-1].event_name == "customer_changed"
            assert session.entries[-1].caused_by == session.entries[-2].id
            assert any("event=customer_changed" in line for line in app.query_one(Log).lines)

            await pilot.press("u")
            await select(app, pilot, "order-1")
            assert button_for(app, "submit").disabled
            await pilot.press("o")
            assert "customer → company-1" in app.screen.query_one("#modal-body", Static).content
            await pilot.press("escape", "r")
            await pilot.pause()
            assert app.query_one(DataTable).get_cell("order-1", "state") == "Не запущен"
            assert not app.query_one(Log).lines
            assert not session.entries

    run(scenario())


def test_tui_accepts_action_ids_with_punctuation_and_clears_controls_on_empty_reload(tmp_path):
    config = tmp_path / "workflow.yaml"
    configured = (CONFIGS / "3-1-1" / "order_workflow.yaml").read_text(encoding="utf-8")
    config.write_text(configured.replace("finish,", "finish.review,"), encoding="utf-8")

    async def scenario():
        session = WorkflowSession.from_yaml(config)
        app = WorkflowTeaApp(session)
        async with app.run_test(size=(80, 24)) as pilot:
            await pilot.press("s")
            await pilot.pause()
            await click_action(app, pilot, "finish.review")
            assert session.describe_object("order-1").state_id == "composition"
            config.write_text("{}\n", encoding="utf-8")
            await pilot.press("l")
            await pilot.pause()
            assert app.query_one(DataTable).row_count == 0
            assert app.query_one("#btn-start", Button).disabled
            assert app.query_one("#btn-modal", Button).disabled
            assert not list(app.query(ActionButton))

    run(scenario())


def test_tui_entrypoint_accepts_audit_path(monkeypatch, tmp_path):
    path = tmp_path / "audit.jsonl"
    calls = []
    monkeypatch.setattr(sys, "argv", ["fsm-workflow-tui", "workflow.yaml", "--audit-log", str(path)])
    monkeypatch.setattr(tui, "run_tui", lambda config, *, audit_log_path: calls.append((config, audit_log_path)))
    tui.main()
    assert calls == [("workflow.yaml", path)]


def test_tui_entrypoint_rejects_invalid_audit_path_before_opening_ui(monkeypatch, tmp_path, capsys):
    path = tmp_path / "missing" / "audit.jsonl"
    config = CONFIGS / "3-1-1" / "order_workflow.yaml"
    monkeypatch.setattr(sys, "argv", ["fsm-workflow-tui", str(config), "--audit-log", str(path)])
    with pytest.raises(SystemExit) as exc:
        tui.main()
    assert exc.value.code == 2
    error = capsys.readouterr().err
    assert f"Не удалось открыть журнал {path}" in error
    assert "Traceback" not in error
    assert not path.parent.exists()


def test_tui_keeps_command_and_events_when_audit_path_disappears(tmp_path):
    async def scenario():
        folder = tmp_path / "logs"
        folder.mkdir()
        path = folder / "tui.jsonl"
        saved = tmp_path / "saved"
        session = WorkflowSession.from_yaml(CONFIGS / "3-1-2" / "interacting_orders.yaml")
        session.start_process("ivanov", "order-1")
        session.start_process("petrov", "company-1")
        session.run_action("petrov", "company-1", "approve")
        session.run_action("ivanov", "order-1", "submit")
        app = WorkflowTeaApp(session, audit_log_path=path)
        assert path.is_file()
        async with app.run_test(size=(80, 24)) as pilot:
            await pilot.press("u")
            await select(app, pilot, "company-1")
            folder.rename(saved)
            await click_action(app, pilot, "revise")
            assert session.describe_object("order-1").state_id == "preparing"
            assert session.entries[-1].event_name == "customer_changed"
            assert "2 в очереди" in app.query_one("#session-status", Label).content
            assert any("JSONL недоступен" in line for line in app.query_one(Log).lines)

            await pilot.press("r")
            await pilot.pause()
            assert not session.entries
            assert "2 в очереди" in app.query_one("#session-status", Label).content
            saved.rename(folder)
            await pilot.press("t")
            await pilot.pause()
            assert app.query_one("#session-status", Label).content == "Очередь JSONL записана"
            entries = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
            assert [entry["entry_type"] for entry in entries] == ["command", "event"]
            assert entries[1]["caused_by"] == entries[0]["id"]
            await pilot.press("t")
            await pilot.pause()
            assert len(path.read_text(encoding="utf-8").splitlines()) == 2

    run(scenario())


def test_tui_reset_explains_how_to_restart_for_user_without_start_role():
    async def scenario():
        session = WorkflowSession.from_yaml(CONFIGS / "3-1-1" / "order_workflow.yaml")
        app = WorkflowTeaApp(session)
        async with app.run_test(size=(38, 17)) as pilot:
            key_burst(app, "s", "u", "r")
            await pilot.pause()
            assert not session.instances
            assert app.query_one("#btn-start", Button).disabled
            assert "petrov" in app.query_one("#btn-user", Button).label.plain
            assert "u → ivanov, затем s" in app.query_one("#session-status", Label).content
            key_burst(app, "u", "u", "s")
            await pilot.pause()
            assert session.describe_object("order-1").state_id == "registration"
            assert session.entries[-1].user == "ivanov"

    run(scenario())


def test_tui_fullscreen_log_fits_a_short_terminal_and_restores_focus():
    async def scenario():
        session = WorkflowSession.from_yaml(CONFIGS / "3-1-1" / "order_workflow.yaml")
        app = WorkflowTeaApp(session)
        async with app.run_test(size=(38, 17)) as pilot:
            await pilot.press("s")
            await pilot.pause()
            table = app.query_one(DataTable)
            assert app.focused is table
            await pilot.press("f")
            await pilot.pause()
            await pilot.resize_terminal(28, 13)
            await pilot.pause()
            log = app.query_one(Log)
            pane = app.query_one("#right-pane", VerticalScroll)
            assert not app.query_one("#left-pane").display
            assert not app.query_one("#session-controls").display
            assert not app.query_one("#actions-bar").display
            assert pane.content_region.contains_region(log.region)
            assert log.lines and app.focused is log
            await pilot.press("r", "s")
            await pilot.pause()
            assert [entry.result for entry in session.entries] == ["accepted"]
            await pilot.press("f")
            await pilot.pause()
            assert app.query_one("#session-controls").display
            assert app.query_one("#actions-bar").display
            assert app.focused is table
            assert session.describe_object("order-1").state_id == "registration"

    run(scenario())


def test_tui_history_and_session_menu_are_reachable_by_mouse():
    async def scenario():
        session = WorkflowSession.from_yaml(CONFIGS / "3-1-1" / "order_workflow.yaml")
        app = WorkflowTeaApp(session)
        async with app.run_test(size=(50, 23)) as pilot:
            await pilot.pause()
            assert await pilot.click("#btn-start")
            await pilot.pause()
            assert not app.query_one(Log).display
            assert await pilot.click("#btn-history")
            await pilot.pause()
            assert app.query_one(Log).display and app.query_one(Log).lines
            history = app.query_one("#btn-history", Button)
            assert history.label.plain == "← Назад"
            await pilot.pause(history.active_effect_duration)
            assert await pilot.click("#btn-history")
            await pilot.pause()
            assert not app.query_one(Log).display
            assert session.describe_object("order-1").state_id == "registration"
            assert await pilot.click("#btn-menu")
            await pilot.pause()
            assert await pilot.click("#session-option-1")
            await pilot.pause()
            assert session.describe_object("order-1").state_id is None
            assert app.query_one("#btn-start", Button).display

    run(scenario())


def test_tui_reflows_buttons_and_keeps_them_reachable_when_terminal_resizes():
    async def scenario():
        session = WorkflowSession.from_yaml(CONFIGS / "3-1-1" / "order_workflow.yaml")
        app = WorkflowTeaApp(session)
        async with app.run_test(size=(160, 34)) as pilot:
            await pilot.press("s")
            await pilot.pause()
            await click_action(app, pilot, "finish")
            await pilot.press("u")
            await pilot.pause()
            await click_action(app, pilot, "agree")
            assert session.describe_object("order-1").state_id == "price"

            left = app.query_one("#left-pane")
            right = app.query_one("#right-pane", VerticalScroll)
            toolbar = app.query_one("#session-heading")
            actions = app.query_one("#actions-bar", ItemGrid)
            assert left.region.right == right.region.x
            wide_rows = len({button.region.y for button in actions.query(Button)})

            for width, height in ((56, 24), (38, 17), (28, 13)):
                await pilot.resize_terminal(width, height)
                await pilot.pause()
                assert left.region.x == right.region.x == 0
                assert left.region.bottom == right.region.y
                assert len({button.region.y for button in actions.query(Button)}) > wide_rows
                assert not right.show_horizontal_scrollbar
                for button in right.query(Button):
                    if button.display:
                        assert right.content_region.x <= button.region.x
                        assert button.region.right <= right.content_region.right
                assert all(button.region.right <= toolbar.content_region.right for button in toolbar.query(Button))

            app.query_one(DataTable).focus()
            await pilot.press("tab", "tab", "tab")
            await pilot.pause()
            last_action = button_for(app, "correct")
            assert app.focused is last_action
            assert right.content_region.overlaps(last_action.region)
            assert await pilot.click(f"#{last_action.id}")
            await pilot.pause()
            assert session.describe_object("order-1").state_id == "composition"

            await pilot.resize_terminal(160, 34)
            await pilot.pause()
            assert left.region.right == right.region.x
            assert app.query_one(DataTable).get_cell("order-1", "state") == "Согласование состава"

    run(scenario())


@pytest.mark.skipif(
    not (CONFIGS / "medtech_ivl_tor.yaml").is_file() or not hasattr(WorkflowSession, "update_parameter"),
    reason="requires the 3-2 configuration and engine",
)
def test_tui_32_changes_same_sensor_and_accepts_device_with_audit(tmp_path):
    async def scenario():
        audit_path = tmp_path / "tui.jsonl"
        session = WorkflowSession.from_yaml(CONFIGS / "medtech_ivl_tor.yaml")
        app = WorkflowTeaApp(session, audit_log_path=audit_path)
        async with app.run_test(size=(80, 24)) as pilot:
            for oid in ("ivl-4087", "dk-18-bad", "bp-09"):
                await select(app, pilot, oid)
                await pilot.press("s")
                await pilot.pause()
            await select(app, pilot, "ivl-4087")
            await pilot.press("a")
            await pilot.pause()
            metadata = app.screen.query_one(Input)
            prefix = '{"date":"2026-07-19","comment":"'
            metadata.focus()
            await pilot.pause()
            metadata.value = prefix
            await pilot.press("end", "u", "s", "r", "l")
            assert metadata.value == prefix + "usrl"
            metadata.value += '"}'
            assert await pilot.click("#input-dialog-submit")
            await pilot.pause()
            assert session.describe_object("ivl-4087").state_id == "maintenance"

            await select(app, pilot, "bp-09")
            await click_action(app, pilot, "test_ok")
            await select(app, pilot, "dk-18-bad")
            assert button_for(app, "calibrate").disabled
            await pilot.press("e")
            await pilot.pause()
            app.screen.query_one(Select).value = "error_pct"
            await pilot.pause()
            await pilot.resize_terminal(38, 17)
            await pilot.pause()
            form = app.screen.query_one("#input-dialog", VerticalScroll)
            form_buttons = list(form.query(Button))
            assert len({button.region.y for button in form_buttons}) == 2
            assert all(button.region.right <= form.content_region.right for button in form_buttons)
            value = app.screen.query_one(Input)
            assert value.value == "6.4"
            value.value = "not a number"
            value.focus()
            await pilot.press("enter")
            await pilot.pause()
            assert "десятичное число" in app.screen.query_one("#input-dialog-error", Static).content
            value.value = ""
            value.focus()
            await pilot.press("1", ".", "1", "tab")
            await pilot.pause()
            save = form.query_one("#input-dialog-submit", Button)
            assert app.focused is save
            assert form.content_region.overlaps(save.region)
            assert await pilot.click("#input-dialog-submit")
            await pilot.pause()
            assert session.describe_object("dk-18-bad").values["error_pct"] == "1.1"
            assert any("error_pct: 6.4 → 1.1" in line for line in app.query_one(Log).lines)

            await pilot.resize_terminal(80, 24)
            await pilot.pause()
            await click_action(app, pilot, "calibrate")
            await select(app, pilot, "ivl-4087")
            await click_action(app, pilot, "submit_work")
            await pilot.press("u")
            await pilot.pause()
            await click_action(app, pilot, "accept_work")
            assert session.describe_object("ivl-4087").state_id == "operating"

        entries = [json.loads(line) for line in audit_path.read_text(encoding="utf-8").splitlines()]
        update = next(entry for entry in entries if entry.get("parameter_changes"))
        assert update["object_id"] == "dk-18-bad"
        assert update["parameter_changes"] == {"error_pct": {"before": "6.4", "after": "1.1"}}
        assert any(entry.get("metadata") == {"date": "2026-07-19", "comment": "usrl"} for entry in entries)

    run(scenario())
