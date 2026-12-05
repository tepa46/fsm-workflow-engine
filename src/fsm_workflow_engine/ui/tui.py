from __future__ import annotations

from dataclasses import dataclass, replace
import sys
from pathlib import Path

from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical
from textual.message import Message
from textual.screen import ModalScreen
from textual.widgets import Button, DataTable, Footer, Header, Label, Log, Static

from ..audit import LogEntry
from ..domain.objects import ObjectId
from ..parser import ConfigParseError
from ..services import ObjectSummary, WorkflowSession

# --- 1. Msg (события / команды цикла tea) ---


class SelectUserMsg(Message):
    def __init__(self, user_id: str) -> None:
        super().__init__()
        self.user_id = user_id


class SelectObjectMsg(Message):
    def __init__(self, object_id: ObjectId) -> None:
        super().__init__()
        self.object_id = object_id


class StartProcessMsg(Message):
    pass


class TriggerActionMsg(Message):
    def __init__(self, action_id: str) -> None:
        super().__init__()
        self.action_id = action_id


class ReloadConfigMsg(Message):
    pass


class ResetSessionMsg(Message):
    pass


class ToggleSwapPanesMsg(Message):
    pass


class ToggleExpandLogMsg(Message):
    pass


# --- 2. Model (состояние экрана) ---


@dataclass(frozen=True)
class TeaModel:
    user_ids: tuple[str, ...]
    selected_user_idx: int
    object_ids: tuple[ObjectId, ...]
    selected_object_idx: int
    status_text: str = "Готово"
    is_error: bool = False
    swapped_panes: bool = False
    expanded_log: bool = False

    @property
    def current_user_id(self) -> str | None:
        if not self.user_ids:
            return None
        return self.user_ids[self.selected_user_idx % len(self.user_ids)]

    @property
    def current_object_id(self) -> ObjectId | None:
        if not self.object_ids:
            return None
        return self.object_ids[self.selected_object_idx % len(self.object_ids)]


# --- 3. Модальное окно деталей объекта ---


class ObjectDetailModal(ModalScreen[None]):
    """Отдельное всплывающее окно с подробной карточкой выбранного объекта."""

    BINDINGS = [
        Binding("escape", "dismiss_modal", "Закрыть"),
        Binding("o", "dismiss_modal", "Закрыть"),
    ]

    CSS = """
    ObjectDetailModal {
        align: center middle;
    }
    #modal-box {
        width: 76%;
        max-width: 100;
        height: auto;
        max-height: 82%;
        padding: 1 2;
        background: $surface;
        border: heavy $accent;
    }
    #modal-title {
        text-style: bold;
        margin-bottom: 1;
    }
    #modal-body {
        height: auto;
        margin-bottom: 1;
    }
    """

    def __init__(self, summary: ObjectSummary) -> None:
        super().__init__()
        self._summary = summary

    def compose(self) -> ComposeResult:
        s = self._summary
        proc_state = (
            f"запущен в {s.state_id} ({s.state_title})"
            if s.running
            else ("не запущен" if s.has_template else "шаблон отсутствует")
        )
        body_lines = [
            f"ID объекта: {s.object_id}",
            f"Класс: {s.class_title} ({s.class_id})",
            f"Шаблон процесса: {s.template_id or '-'}",
            f"Состояние: {proc_state}",
            f"Финальное состояние: {'да' if s.is_final else 'нет'}",
            f"Последнее действие: {s.last_action or '-'}",
            "",
            f"Параметры: {s.values}",
            f"Связи: {s.links}",
        ]
        with Vertical(id="modal-box"):
            yield Label(f"Карточка объекта: {s.object_id}", id="modal-title")
            yield Static("\n".join(body_lines), id="modal-body")
            yield Button("Закрыть (Esc / o)", id="btn-close-modal", variant="primary")

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "btn-close-modal":
            self.dismiss(None)

    def action_dismiss_modal(self) -> None:
        self.dismiss(None)


# --- 4. View + Update (Textual App) ---


class WorkflowTeaApp(App[None]):
    """Терминальный интерфейс в стиле Bubble Tea (Model - Msg - Update - View)."""

    TITLE = "FSM Workflow Engine - TEA TUI"
    CSS = """
    Screen {
        layout: vertical;
    }
    #top-bar {
        height: 3;
        padding: 0 1;
        background: $panel;
        border: solid $primary;
    }
    #main-split {
        height: 1fr;
    }
    #left-pane {
        width: 38%;
        border: solid $secondary;
        padding: 0 1;
    }
    #right-pane {
        width: 62%;
        border: solid $secondary;
        padding: 0 1;
    }
    #right-pane.full-width {
        width: 100%;
    }
    .hidden-pane {
        display: none;
    }
    #object-card {
        height: auto;
        min-height: 9;
        padding: 1;
        margin-bottom: 1;
        border: round $accent;
    }
    #actions-bar {
        height: auto;
        margin-bottom: 1;
    }
    #audit-log {
        height: 1fr;
        border: solid $panel-lighten-2;
    }
    .error-banner {
        color: $error;
    }
    .ok-banner {
        color: $success;
    }
    """

    BINDINGS = [
        Binding("u", "cycle_user", "User"),
        Binding("s", "start_proc", "Start"),
        Binding("o", "open_object_modal", "Карточка"),
        Binding("m", "swap_panes", "Swap панелей"),
        Binding("f", "toggle_expand_log", "Лог во весь экран"),
        Binding("l", "reload_cfg", "Reload YAML"),
        Binding("r", "reset_sess", "Reset"),
        Binding("q", "quit", "Выход"),
    ]

    def __init__(self, session: WorkflowSession) -> None:
        super().__init__()
        self._session = session
        self._model = self._build_model_from_session(status="Конфигурация загружена")
        self._rebuilding_buttons = False

    def _build_model_from_session(
        self,
        *,
        status: str,
        is_error: bool = False,
        prev_user: str | None = None,
        prev_obj: ObjectId | None = None,
        swapped_panes: bool = False,
        expanded_log: bool = False,
    ) -> TeaModel:
        user_ids = tuple(self._session.users.keys())
        object_ids = tuple(self._session.objects.keys())

        u_idx = user_ids.index(prev_user) if prev_user in user_ids else 0
        o_idx = object_ids.index(prev_obj) if prev_obj in object_ids else 0

        return TeaModel(
            user_ids=user_ids,
            selected_user_idx=u_idx,
            object_ids=object_ids,
            selected_object_idx=o_idx,
            status_text=status,
            is_error=is_error,
            swapped_panes=swapped_panes,
            expanded_log=expanded_log,
        )

    def compose(self) -> ComposeResult:
        yield Header(show_clock=True)
        with Horizontal(id="top-bar"):
            yield Label("", id="session-banner")
        with Horizontal(id="main-split"):
            with Vertical(id="left-pane"):
                yield Label("Объекты конфигурации", id="objects-title")
                yield DataTable(id="objects-table", cursor_type="row")
            with Vertical(id="right-pane"):
                yield Static("", id="object-card")
                with Horizontal(id="actions-bar"):
                    yield Button("Start (s)", id="btn-start", variant="primary")
                    yield Button("Окно объекта (o)", id="btn-modal")
                    yield Button("Swap (m)", id="btn-swap")
                    yield Button("Reload (l)", id="btn-reload")
                    yield Button("Reset (r)", id="btn-reset", variant="warning")
                yield Label("Журнал аудита (LogEntry)", id="log-title")
                yield Log(id="audit-log", highlight=True)
        yield Footer()

    def on_mount(self) -> None:
        table = self.query_one("#objects-table", DataTable)
        table.add_columns("ID", "Класс", "Состояние")
        self._render_view()

    # --- Actions / Bindings ---

    def action_cycle_user(self) -> None:
        if not self._model.user_ids:
            return
        next_idx = (self._model.selected_user_idx + 1) % len(self._model.user_ids)
        self.post_message(SelectUserMsg(self._model.user_ids[next_idx]))

    def action_start_proc(self) -> None:
        self.post_message(StartProcessMsg())

    def action_open_object_modal(self) -> None:
        oid = self._model.current_object_id
        if oid is None:
            return
        summary = self._session.describe_object(oid)
        self.push_screen(ObjectDetailModal(summary))

    def action_swap_panes(self) -> None:
        self.post_message(ToggleSwapPanesMsg())

    def action_toggle_expand_log(self) -> None:
        self.post_message(ToggleExpandLogMsg())

    def action_reload_cfg(self) -> None:
        self.post_message(ReloadConfigMsg())

    def action_reset_sess(self) -> None:
        self.post_message(ResetSessionMsg())

    def on_button_pressed(self, event: Button.Pressed) -> None:
        btn_id = event.button.id
        if btn_id == "btn-start":
            self.post_message(StartProcessMsg())
        elif btn_id == "btn-modal":
            self.action_open_object_modal()
        elif btn_id == "btn-swap":
            self.post_message(ToggleSwapPanesMsg())
        elif btn_id == "btn-reload":
            self.post_message(ReloadConfigMsg())
        elif btn_id == "btn-reset":
            self.post_message(ResetSessionMsg())
        elif btn_id and btn_id.startswith("act-"):
            action_id = btn_id.removeprefix("act-")
            self.post_message(TriggerActionMsg(action_id))

    def on_data_table_row_selected(self, event: DataTable.RowSelected) -> None:
        if event.row_key and event.row_key.value is not None:
            self.post_message(SelectObjectMsg(ObjectId(str(event.row_key.value))))

    # --- Update обработчики сообщений ---

    def on_toggle_swap_panes_msg(self, _message: ToggleSwapPanesMsg) -> None:
        next_swapped = not self._model.swapped_panes
        self._model = replace(
            self._model,
            swapped_panes=next_swapped,
            status_text="Панели поменяны местами" if next_swapped else "Исходный порядок панелей",
            is_error=False,
        )
        self._apply_layout_state()
        self._render_view()

    def on_toggle_expand_log_msg(self, _message: ToggleExpandLogMsg) -> None:
        next_expanded = not self._model.expanded_log
        self._model = replace(
            self._model,
            expanded_log=next_expanded,
            status_text="Режим расширенного журнала" if next_expanded else "Стандартный вид панелей",
            is_error=False,
        )
        self._apply_layout_state()
        self._render_view()

    def on_select_user_msg(self, message: SelectUserMsg) -> None:
        if message.user_id in self._model.user_ids:
            idx = self._model.user_ids.index(message.user_id)
            self._model = replace(
                self._model,
                selected_user_idx=idx,
                status_text=f"Активный пользователь: {message.user_id}",
                is_error=False,
            )
            self._render_view()

    def on_select_object_msg(self, message: SelectObjectMsg) -> None:
        if message.object_id in self._model.object_ids:
            idx = self._model.object_ids.index(message.object_id)
            self._model = replace(
                self._model,
                selected_object_idx=idx,
                status_text=f"Выбран объект: {message.object_id}",
                is_error=False,
            )
            self._render_view()

    def on_start_process_msg(self, _message: StartProcessMsg) -> None:
        uid = self._model.current_user_id
        oid = self._model.current_object_id
        if uid is None or oid is None:
            return
        offset = len(self._session.entries)
        entry = self._session.start_process(uid, oid)
        for record in self._session.entries[offset:]:
            self._append_log_entry(record)
        self._model = replace(
            self._model,
            status_text=self._format_entry_status(entry),
            is_error=entry.result != "accepted",
        )
        self._render_view()

    def on_trigger_action_msg(self, message: TriggerActionMsg) -> None:
        uid = self._model.current_user_id
        oid = self._model.current_object_id
        if uid is None or oid is None:
            return
        offset = len(self._session.entries)
        entry = self._session.run_action(uid, oid, message.action_id)
        for record in self._session.entries[offset:]:
            self._append_log_entry(record)
        self._model = replace(
            self._model,
            status_text=self._format_entry_status(entry),
            is_error=entry.result != "accepted",
        )
        self._render_view()

    def on_reload_config_msg(self, _message: ReloadConfigMsg) -> None:
        prev_u = self._model.current_user_id
        prev_o = self._model.current_object_id
        try:
            self._session.reload_yaml()
        except ConfigParseError as exc:
            self._model = replace(
                self._model,
                status_text=f"Ошибка перезагрузки: {exc}",
                is_error=True,
            )
            self._render_view()
            return

        log_widget = self.query_one("#audit-log", Log)
        log_widget.clear()
        self._model = self._build_model_from_session(
            status="YAML перезагружен, сессия сброшена",
            is_error=False,
            prev_user=prev_u,
            prev_obj=prev_o,
            swapped_panes=self._model.swapped_panes,
            expanded_log=self._model.expanded_log,
        )
        self._apply_layout_state()
        self._render_view()

    def on_reset_session_msg(self, _message: ResetSessionMsg) -> None:
        prev_u = self._model.current_user_id
        prev_o = self._model.current_object_id
        self._session.reset()
        log_widget = self.query_one("#audit-log", Log)
        log_widget.clear()
        self._model = self._build_model_from_session(
            status="Сессия сброшена к исходному состоянию",
            is_error=False,
            prev_user=prev_u,
            prev_obj=prev_o,
            swapped_panes=self._model.swapped_panes,
            expanded_log=self._model.expanded_log,
        )
        self._apply_layout_state()
        self._render_view()

    # --- Управление раскладкой и View рендер ---

    def _apply_layout_state(self) -> None:
        split = self.query_one("#main-split", Horizontal)
        left_pane = self.query_one("#left-pane", Vertical)
        right_pane = self.query_one("#right-pane", Vertical)
        card = self.query_one("#object-card", Static)

        if self._model.swapped_panes:
            split.move_child(right_pane, before=left_pane)
        else:
            split.move_child(left_pane, before=right_pane)

        if self._model.expanded_log:
            left_pane.add_class("hidden-pane")
            card.add_class("hidden-pane")
            right_pane.add_class("full-width")
        else:
            left_pane.remove_class("hidden-pane")
            card.remove_class("hidden-pane")
            right_pane.remove_class("full-width")

    def _render_view(self) -> None:
        uid = self._model.current_user_id
        user = self._session.users.get(uid) if uid else None
        roles_str = ", ".join(sorted(user.roles)) if user else "-"

        banner = self.query_one("#session-banner", Label)
        banner.update(
            f"User: {uid or '-'} [{roles_str}]  |  "
            f"Instances: {len(self._session.instances)}/{len(self._session.objects)}  |  "
            f"{self._model.status_text}"
        )
        banner.set_classes("error-banner" if self._model.is_error else "ok-banner")

        table = self.query_one("#objects-table", DataTable)
        prev_cursor = table.cursor_row
        table.clear()
        for oid in self._model.object_ids:
            summary: ObjectSummary = self._session.describe_object(oid)
            state_label = (
                f"{summary.state_id} (FINAL)"
                if summary.is_final
                else (summary.state_id or ("ready" if summary.has_template else "no-tpl"))
            )
            table.add_row(str(oid), summary.class_id, state_label, key=str(oid))
        if self._model.object_ids and 0 <= prev_cursor < len(self._model.object_ids):
            table.move_cursor(row=prev_cursor, column=0)

        card = self.query_one("#object-card", Static)
        oid = self._model.current_object_id
        if oid is None:
            card.update("Нет объектов в конфигурации")
            return

        summary = self._session.describe_object(oid)
        lines = [
            f"Объект: {summary.object_id}",
            f"Класс: {summary.class_title} ({summary.class_id})",
            (
                f"Процесс: запущен в {summary.state_id}"
                if summary.running
                else ("не запущен" if summary.has_template else "шаблон отсутствует")
            ),
            f"Последнее действие: {summary.last_action or '-'}",
            f"Параметры: {summary.values}",
            f"Связи: {summary.links}",
        ]
        card.update("\n".join(lines))

        self.run_worker(self._rebuild_action_buttons(uid, oid, summary), exclusive=True, group="buttons")

    async def _rebuild_action_buttons(
        self,
        uid: str | None,
        oid: ObjectId,
        summary: ObjectSummary,
    ) -> None:
        if self._rebuilding_buttons:
            return
        self._rebuilding_buttons = True
        try:
            bar = self.query_one("#actions-bar", Horizontal)
            dynamic_buttons = [child for child in bar.children if child.id and child.id.startswith("act-")]
            if dynamic_buttons:
                await bar.remove_children(dynamic_buttons)

            btn_start = self.query_one("#btn-start", Button)
            if uid is None:
                btn_start.disabled = True
            else:
                allowed_start, _ = self._session.can_start(uid, oid)
                btn_start.disabled = not allowed_start

            if uid is None or not summary.running:
                return

            actions = self._session.list_actions(uid, oid)
            new_buttons: list[Button] = []
            for item in actions:
                targets = ",".join(item.target_states) if item.target_states else "?"
                label = f"{item.action.id} -> {targets}"
                enabled = item.executable
                btn = Button(
                    label,
                    id=f"act-{item.action.id}",
                    variant="success" if enabled else "default",
                )
                btn.disabled = not enabled
                new_buttons.append(btn)

            if new_buttons:
                await bar.mount(*new_buttons)
        finally:
            self._rebuilding_buttons = False

    def _append_log_entry(self, entry: LogEntry) -> None:
        log_widget = self.query_one("#audit-log", Log)
        transition = f"{entry.state_before or '-'} -> {entry.state_after or '-'}"
        reason_part = f" | reason: {entry.reason}" if entry.reason else ""
        actor = f"user={entry.user or '-'}"
        if entry.entry_type == "event":
            actor = f"event={entry.event_name} from={entry.source_object} caused_by={entry.caused_by}"
        log_widget.write_line(
            f"[{entry.result.upper()}] id={entry.id} {actor} obj={entry.object_id} ({transition}){reason_part}"
        )

    @staticmethod
    def _format_entry_status(entry: LogEntry) -> str:
        base = f"{entry.result}: {entry.object_id or '-'} ({entry.state_before or '-'} -> {entry.state_after or '-'})"
        if entry.reason:
            return f"{base} - {entry.reason}"
        return base


def run_tui(config_path: str | Path, *, audit_log_path: str | Path | None = None) -> None:
    session = WorkflowSession.from_yaml(config_path, audit_log_path=audit_log_path)
    app = WorkflowTeaApp(session)
    app.run()


def main() -> None:
    cfg_arg = sys.argv[1] if len(sys.argv) > 1 else "configs/sample_config.yaml"
    run_tui(cfg_arg)
