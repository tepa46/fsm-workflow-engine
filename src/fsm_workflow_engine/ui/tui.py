from __future__ import annotations

import argparse
from collections.abc import Callable
from dataclasses import dataclass, replace
from inspect import signature
from pathlib import Path

from rich.text import Text
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, ItemGrid, Vertical, VerticalScroll
from textual.events import Resize
from textual.message import Message
from textual.screen import ModalScreen
from textual.widgets import Button, DataTable, Footer, Label, Log, Static
from textual.widget import Widget

from ..audit import LogEntry
from ..domain.objects import GroundType, ObjectId, Parameter
from ..parser import ConfigParseError
from ..services import ObjectSummary, WorkflowSession
from .audit_sink import AuditPathError, TerminalAudit
from .dialogs import ChoiceInputModal, SelectionModal, parse_action_metadata, parse_scalar

# --- 1. Msg (события / команды цикла tea) ---


class CycleUserMsg(Message):
    pass


class SelectUserMsg(Message):
    def __init__(self, user_id: str) -> None:
        super().__init__()
        self.user_id = user_id


class MoveObjectCursorMsg(Message):
    def __init__(self, motion: str) -> None:
        super().__init__()
        self.motion = motion


class StartProcessMsg(Message):
    def __init__(self) -> None:
        super().__init__()
        self.object_id: ObjectId | None = None


class TriggerActionMsg(Message):
    def __init__(
        self, target: CommandTarget, action_id: str, *, metadata: dict[str, str] | None = None,
    ) -> None:
        super().__init__()
        self.target = target
        self.action_id = action_id
        self.metadata = metadata


class UpdateParameterMsg(Message):
    def __init__(self, user: str, object_id: ObjectId, parameter_id: str, value: object) -> None:
        super().__init__()
        self.user = user
        self.object_id = object_id
        self.parameter_id = parameter_id
        self.value = value


class ReloadConfigMsg(Message):
    pass


class ResetSessionMsg(Message):
    pass


class ToggleSwapPanesMsg(Message):
    pass


class ToggleExpandLogMsg(Message):
    pass


@dataclass(frozen=True)
class CommandTarget:
    user_id: str
    object_id: ObjectId


class ObjectTable(DataTable):
    @property
    def pointed_object(self) -> ObjectId | None:
        if not 0 <= self.cursor_row < self.row_count:
            return None
        key = self.ordered_rows[self.cursor_row].key.value
        return ObjectId(key) if key is not None else None

    def on_move_object_cursor_msg(self, message: MoveObjectCursorMsg) -> None:
        message.stop()
        {
            "up": self.action_cursor_up,
            "down": self.action_cursor_down,
            "pageup": self.action_page_up,
            "pagedown": self.action_page_down,
            "top": self.action_scroll_top,
            "bottom": self.action_scroll_bottom,
        }[message.motion]()

    def on_start_process_msg(self, message: StartProcessMsg) -> None:
        # Cursor input and start requests share this queue. Capture the row
        # before bubbling to the app, where highlight notifications may lag.
        message.object_id = self.pointed_object


class ActionButton(Button):
    def __init__(self, target: CommandTarget, label: str, action_id: str, index: int) -> None:
        super().__init__(Text(label), id=f"action-{index}")
        self.target = target
        self.action_id = action_id


class WorkflowPane(Horizontal):
    def on_resize(self, event: Resize) -> None:
        self.set_class(event.size.width < 72, "stacked")
        self.set_class(event.size.height < 17, "short")
        self.set_class(event.size.height < 10, "very-short")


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
    #modal-scroll {
        height: auto;
        max-height: 54vh;
    }
    #btn-close-modal {
        width: 100%;
        min-width: 0;
        text-wrap: wrap;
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
            "Параметры",
            *[f"  {key} = {_display_value(value)}" for key, value in s.values.items()],
            *(["  —"] if not s.values else []),
            "Связи",
            *[f"  {key} → {', '.join(targets) or '—'}" for key, targets in s.links.items()],
            *(["  —"] if not s.links else []),
        ]
        with Vertical(id="modal-box"):
            yield Label(f"Карточка объекта: {s.object_id}", id="modal-title", markup=False)
            with VerticalScroll(id="modal-scroll"):
                yield Static("\n".join(body_lines), id="modal-body", markup=False)
            yield Button("Закрыть (Esc / o)", id="btn-close-modal", variant="primary")

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "btn-close-modal":
            self.dismiss(None)

    def action_dismiss_modal(self) -> None:
        self.dismiss(None)


def _display_value(value: object) -> str:
    if isinstance(value, dict) and "object_id" in value:
        return str(value["object_id"])
    if isinstance(value, list):
        return "[" + ", ".join(_display_value(item) for item in value) + "]"
    return str(value) if value is not None else "—"


# --- 4. View + Update (Textual App) ---


class WorkflowTeaApp(App[None]):
    """Терминальный интерфейс в стиле Bubble Tea (Model - Msg - Update - View)."""

    TITLE = "Рабочий процесс"
    CSS = """
    Screen {
        layout: vertical;
    }
    #top-bar {
        height: 4;
        padding: 0 1;
        background: $panel;
    }
    #session-banner, #session-status {
        width: 100%;
        height: 1;
        text-overflow: ellipsis;
        text-wrap: nowrap;
    }
    #session-heading {
        height: 3;
    }
    #session-heading #session-banner {
        width: 1fr;
        height: 3;
        content-align: left middle;
        padding: 0 1;
    }
    #session-heading Button {
        width: auto;
        min-width: 0;
        max-width: 38%;
        height: 3;
        text-overflow: ellipsis;
        text-wrap: nowrap;
    }
    #main-split {
        height: 1fr;
    }
    #main-split.stacked {
        layout: vertical;
    }
    #left-pane {
        width: 38%;
        background: $surface;
        border-right: solid $panel-lighten-2;
        padding: 0 1;
    }
    #right-pane {
        width: 62%;
        padding: 0 1;
        scrollbar-gutter: stable;
        scrollbar-size-vertical: 1;
    }
    #main-split.stacked #left-pane {
        width: 100%;
        height: 34%;
        min-height: 5;
        max-height: 9;
        border: none;
        border-bottom: solid $panel-lighten-2;
    }
    #main-split.stacked #right-pane {
        width: 100%;
        height: 1fr;
    }
    #main-split.stacked.very-short #left-pane {
        height: 3;
        min-height: 3;
        border: none;
    }
    #main-split.stacked.very-short #right-pane {
        border: none;
    }
    #main-split.very-short #object-card, #main-split.short #objects-title {
        display: none;
    }
    #objects-title {
        text-style: bold;
    }
    #objects-table {
        height: 1fr;
    }
    #right-pane.full-width {
        width: 100%;
    }
    .hidden-pane {
        display: none;
    }
    #object-card {
        height: auto;
        padding: 0 1;
        background: $boost;
        text-style: bold;
    }
    #next-step {
        height: auto;
        color: $text-muted;
        padding: 0 1;
    }
    #session-controls, #actions-bar {
        height: auto;
        grid-gutter: 0 1;
    }
    #session-controls Button, #actions-bar Button, #btn-start, #btn-next-user {
        width: 100%;
        min-width: 0;
        min-height: 3;
        max-height: 5;
        text-wrap: wrap;
        text-overflow: ellipsis;
    }
    #session-controls {
        margin-top: 1;
    }
    #audit-log {
        height: 1fr;
        min-height: 5;
        border: solid $panel-lighten-2;
    }
    #right-pane.full-width #audit-log {
        min-height: 0;
    }
    .error-banner {
        color: $error;
    }
    .ok-banner {
        color: $success;
    }
    """

    BINDINGS = [
        Binding("up", "move_object_cursor('up')", show=False, priority=True),
        Binding("down", "move_object_cursor('down')", show=False, priority=True),
        Binding("pageup", "move_object_cursor('pageup')", show=False, priority=True),
        Binding("pagedown", "move_object_cursor('pagedown')", show=False, priority=True),
        Binding("ctrl+home", "move_object_cursor('top')", show=False, priority=True),
        Binding("ctrl+end", "move_object_cursor('bottom')", show=False, priority=True),
        Binding("u", "cycle_user", "Пользователь", priority=True),
        Binding("s", "start_proc", "Запустить", priority=True),
        Binding("o", "open_object_modal", "Карточка", show=False),
        Binding("e", "edit_parameter", "Параметр", show=False),
        Binding("a", "open_metadata_dialog", "Действие с метаданными", show=False),
        Binding("m", "swap_panes", "Поменять панели", show=False),
        Binding("f", "toggle_expand_log", "История"),
        Binding("t", "retry_audit", "Повтор JSONL", show=False),
        Binding("l", "reload_cfg", "Перечитать YAML", priority=True, show=False),
        Binding("r", "reset_sess", "Сбросить сессию", priority=True, show=False),
        Binding("q", "quit", "Выход"),
    ]

    def __init__(self, session: WorkflowSession, *, audit_log_path: str | Path | None = None) -> None:
        super().__init__()
        self._session = session
        self._audit = TerminalAudit(audit_log_path) if audit_log_path is not None else None
        self._focus_before_expanding: Widget | None = None
        # The 3-2 engine can be merged separately from this UI.
        edit = getattr(session, "update_parameter", None)
        self._update_parameter: Callable[[str, ObjectId, str, object], LogEntry] | None = edit if callable(edit) else None
        self._supports_metadata = "metadata" in signature(session.run_action).parameters
        self._model = self._build_model_from_session(status="Конфигурация загружена")
        self._rendered_objects: tuple[ObjectId, ...] = ()
        self._suggested_users: tuple[str, ...] = ()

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
        if prev_obj in object_ids:
            o_idx = object_ids.index(prev_obj)
        else:
            o_idx = next((
                idx for idx, oid in enumerate(object_ids)
                if user_ids and self._session.can_start(user_ids[u_idx], oid)[0]
            ), 0)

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
        with Vertical(id="top-bar"):
            with Horizontal(id="session-heading"):
                yield Button("Профиль ▾", id="btn-user")
                yield Button("История", id="btn-history")
                yield Button("Меню ▾", id="btn-menu")
                yield Label("", id="session-banner", markup=False)
            yield Label("", id="session-status", markup=False)
        with WorkflowPane(id="main-split"):
            with Vertical(id="left-pane"):
                yield Label("Объекты", id="objects-title")
                yield ObjectTable(id="objects-table", cursor_type="row")
            with VerticalScroll(id="right-pane", can_focus=False):
                yield Static("", id="object-card", markup=False)
                yield Static("", id="next-step", markup=False)
                yield Button("Запустить процесс", id="btn-start", variant="primary")
                yield Button("Сменить пользователя", id="btn-next-user", variant="primary")
                yield ItemGrid(id="actions-bar", min_column_width=28)
                with ItemGrid(id="session-controls", min_column_width=16):
                    yield Button("Открыть карточку", id="btn-modal")
                    if self._update_parameter is not None:
                        yield Button("Изменить параметр", id="btn-update")
                    if self._supports_metadata:
                        yield Button("Действие с примечанием", id="btn-action-meta")
                yield Label("История команд и событий", id="log-title")
                yield Log(id="audit-log", highlight=True)
        yield Footer(compact=True)

    async def on_mount(self) -> None:
        table = self.query_one("#objects-table", DataTable)
        table.add_column("Объект", key="id")
        table.add_column("Этап", key="state")
        for entry in self._session.entries:
            self._append_log_entry(entry)
        await self._render_view()
        table.focus()

    # --- Actions / Bindings ---

    def _post_table_command(self, command: Message) -> None:
        self.query_one(ObjectTable).post_message(command)

    def action_move_object_cursor(self, motion: str) -> None:
        self._post_table_command(MoveObjectCursorMsg(motion))

    def action_cycle_user(self) -> None:
        self._post_table_command(CycleUserMsg())

    def action_choose_user(self, eligible: tuple[str, ...] | None = None) -> None:
        if not self._session.users or self._model.expanded_log:
            return
        roles = self._session.roles
        choices = []
        for uid, user in self._session.users.items():
            if eligible is not None and uid not in eligible:
                continue
            names = ", ".join(roles[role].title if role in roles else role for role in sorted(user.roles))
            choices.append((uid, f"{user.name} ({uid}) · {names or 'без роли'}"))

        def submit(uid: str | None) -> None:
            if uid is not None:
                self._post_table_command(SelectUserMsg(uid))

        self.push_screen(SelectionModal(
            "Кто выполняет действие?", choices, prefix="user-option", selected=self._model.current_user_id,
        ), callback=submit)

    def action_session_menu(self) -> None:
        choices = [
            ("reload_cfg", "Перечитать YAML"),
            ("reset_sess", "Сбросить текущую сессию"),
            ("swap_panes", "Поменять панели местами"),
        ]
        if self._audit is not None:
            choices.append(("retry_audit", "Повторить запись JSONL"))
        choices.append(("quit", "Выйти"))

        async def submit(action: str | None) -> None:
            if action is not None:
                await self.run_action(action)

        self.push_screen(SelectionModal("Действия с сессией", choices, prefix="session-option"), callback=submit)

    def action_start_proc(self) -> None:
        self._post_table_command(StartProcessMsg())

    def action_open_object_modal(self) -> None:
        oid = self.query_one(ObjectTable).pointed_object
        if oid is None:
            return
        summary = self._session.describe_object(oid)
        self.push_screen(ObjectDetailModal(summary))

    def check_action(self, action: str, parameters: tuple[object, ...]) -> bool | None:
        if action == "move_object_cursor":
            return isinstance(self.focused, ObjectTable)
        if action in {"cycle_user", "start_proc", "reload_cfg", "reset_sess"}:
            if self.screen is not self.screen_stack[0]:
                return False
        if self._model.expanded_log and action in {
            "cycle_user", "start_proc", "reload_cfg", "reset_sess", "open_object_modal",
            "edit_parameter", "open_metadata_dialog", "swap_panes",
        }:
            return False
        if action == "edit_parameter" and self._update_parameter is None:
            return False
        if action == "open_metadata_dialog" and not self._supports_metadata:
            return False
        if action == "retry_audit" and self._audit is None:
            return False
        return super().check_action(action, parameters)

    def _scalar_parameters(self, oid: ObjectId) -> dict[str, Parameter]:
        return {
            pid: param for pid, param in self._session.objects[oid].type.parameters.items()
            if isinstance(param.type, GroundType)
        }

    def action_edit_parameter(self) -> None:
        uid, oid = self._model.current_user_id, self.query_one(ObjectTable).pointed_object
        if self._update_parameter is None or uid is None or oid is None:
            return
        parameters = self._scalar_parameters(oid)
        if not parameters:
            return
        summary = self._session.describe_object(oid)
        current = {pid: str(summary.values[pid]) for pid in parameters if pid in summary.values}

        def submit(selection: tuple[str, object] | None) -> None:
            if selection is not None:
                self.post_message(UpdateParameterMsg(uid, oid, *selection))

        self.push_screen(ChoiceInputModal(
            f"Изменить параметр · {oid}",
            "Введите значение. Десятичные числа — через точку.",
            [(f"{parameter.title} ({pid})", pid) for pid, parameter in parameters.items()],
            current,
            lambda pid, raw: parse_scalar(parameters[pid].type, raw),
            submit_label="Записать",
        ), callback=submit)

    def action_open_metadata_dialog(self) -> None:
        uid, oid = self._model.current_user_id, self.query_one(ObjectTable).pointed_object
        if not self._supports_metadata or uid is None or oid is None:
            return
        target = CommandTarget(uid, oid)
        actions = [item.action for item in self._session.list_actions(uid, oid) if item.executable]
        if not actions:
            return

        def submit(selection: tuple[str, dict[str, str]] | None) -> None:
            if selection is not None:
                action_id, metadata = selection
                self.post_message(TriggerActionMsg(target, action_id, metadata=metadata))

        self.push_screen(ChoiceInputModal(
            f"Действие с метаданными · {oid}",
            'Метаданные для журнала, например {"date":"2026-07-19"}',
            [(action.title, action.id) for action in actions],
            {},
            lambda _, raw: parse_action_metadata(raw),
            submit_label="Выполнить",
        ), callback=submit)

    def action_swap_panes(self) -> None:
        self.post_message(ToggleSwapPanesMsg())

    def action_toggle_expand_log(self) -> None:
        self.post_message(ToggleExpandLogMsg())

    async def action_retry_audit(self) -> None:
        if self._audit is None:
            return
        had_pending = bool(self._audit.pending_count)
        self._flush_audit()
        self._model = replace(
            self._model,
            status_text="Очередь JSONL записана" if had_pending else "Нет записей на повтор",
            is_error=self._audit.error is not None,
        )
        await self._render_view()

    def action_reload_cfg(self) -> None:
        self._post_table_command(ReloadConfigMsg())

    def action_reset_sess(self) -> None:
        self._post_table_command(ResetSessionMsg())

    def on_button_pressed(self, event: Button.Pressed) -> None:
        btn_id = event.button.id
        if btn_id == "btn-user":
            self.action_choose_user()
        elif btn_id == "btn-next-user":
            if len(self._suggested_users) == 1:
                self._post_table_command(SelectUserMsg(self._suggested_users[0]))
            elif self._suggested_users:
                self.action_choose_user(self._suggested_users)
        elif btn_id == "btn-history":
            self.action_toggle_expand_log()
        elif btn_id == "btn-menu":
            self.action_session_menu()
        elif btn_id == "btn-start":
            self.action_start_proc()
        elif btn_id == "btn-modal":
            self.action_open_object_modal()
        elif btn_id == "btn-update":
            self.action_edit_parameter()
        elif btn_id == "btn-action-meta":
            self.action_open_metadata_dialog()
        elif isinstance(event.button, ActionButton):
            self.post_message(TriggerActionMsg(event.button.target, event.button.action_id))

    async def on_data_table_row_highlighted(self, event: DataTable.RowHighlighted) -> None:
        if event.cursor_row == event.data_table.cursor_row:
            await self._select_object(event.row_key.value)

    async def on_data_table_row_selected(self, event: DataTable.RowSelected) -> None:
        if event.cursor_row == event.data_table.cursor_row:
            await self._select_object(event.row_key.value)

    async def _select_object(self, oid: str | None) -> None:
        if oid is None or oid == self._model.current_object_id or oid not in self._model.object_ids:
            return
        self._model = replace(
            self._model,
            selected_object_idx=self._model.object_ids.index(ObjectId(oid)),
            status_text=f"Выбран объект: {oid}",
            is_error=False,
        )
        await self._render_view()

    # --- Update обработчики сообщений ---

    async def on_toggle_swap_panes_msg(self, _message: ToggleSwapPanesMsg) -> None:
        next_swapped = not self._model.swapped_panes
        self._model = replace(
            self._model,
            swapped_panes=next_swapped,
            status_text="Панели поменяны местами" if next_swapped else "Исходный порядок панелей",
            is_error=False,
        )
        self._apply_layout_state()
        await self._render_view()

    async def on_toggle_expand_log_msg(self, _message: ToggleExpandLogMsg) -> None:
        next_expanded = not self._model.expanded_log
        if next_expanded:
            self._focus_before_expanding = self.focused
        self._model = replace(
            self._model,
            expanded_log=next_expanded,
        )
        self._apply_layout_state()
        await self._render_view()
        if next_expanded:
            self.query_one("#right-pane", VerticalScroll).scroll_home(animate=False)
            self.query_one("#audit-log", Log).focus()
        else:
            focus = self._focus_before_expanding
            if focus is None or not focus.is_mounted or focus.disabled:
                focus = self.query_one(ObjectTable)
            focus.focus()
            self._focus_before_expanding = None

    async def on_cycle_user_msg(self, _message: CycleUserMsg) -> None:
        if self._model.user_ids:
            idx = (self._model.selected_user_idx + 1) % len(self._model.user_ids)
            await self._select_user(self._model.user_ids[idx])

    async def on_select_user_msg(self, message: SelectUserMsg) -> None:
        await self._select_user(message.user_id)

    async def _select_user(self, uid: str) -> None:
        if uid not in self._model.user_ids:
            return
        self._model = replace(
            self._model,
            selected_user_idx=self._model.user_ids.index(uid),
            status_text=f"Активный пользователь: {uid}",
            is_error=False,
        )
        await self._render_view()

    async def on_start_process_msg(self, message: StartProcessMsg) -> None:
        uid = self._model.current_user_id
        oid = message.object_id
        if uid is None or oid is None:
            return
        offset = len(self._session.entries)
        entry = self._session.start_process(uid, oid)
        await self._show_result(entry, offset)

    async def on_trigger_action_msg(self, message: TriggerActionMsg) -> None:
        offset = len(self._session.entries)
        kwargs = {"metadata": message.metadata} if message.metadata is not None else {}
        entry = self._session.run_action(message.target.user_id, message.target.object_id, message.action_id, **kwargs)
        await self._show_result(entry, offset)

    async def on_update_parameter_msg(self, message: UpdateParameterMsg) -> None:
        if self._update_parameter is None:
            return
        offset = len(self._session.entries)
        entry = self._update_parameter(message.user, message.object_id, message.parameter_id, message.value)
        await self._show_result(entry, offset)

    async def _show_result(self, entry: LogEntry, offset: int) -> None:
        records = self._session.entries[offset:]
        for record in records:
            self._append_log_entry(record)
        if self._audit is not None:
            self._audit.enqueue(records)
            self._flush_audit()
        self._model = replace(
            self._model,
            status_text=self._format_entry_status(entry),
            is_error=entry.result != "accepted",
        )
        await self._render_view()

    def _flush_audit(self) -> None:
        if self._audit is None:
            return
        previous = self._audit.error
        self._audit.flush()
        current = self._audit.error
        log = self.query_one("#audit-log", Log)
        if current is not None and str(current) != str(previous):
            log.write_line(f"JSONL недоступен. Команды остаются в памяти: {current}")
        elif previous is not None and current is None:
            log.write_line("Запись JSONL восстановлена. Очередь записана.")

    async def on_reload_config_msg(self, _message: ReloadConfigMsg) -> None:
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
            await self._render_view()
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
        await self._render_view()

    async def on_reset_session_msg(self, _message: ResetSessionMsg) -> None:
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
        self._model = replace(self._model, status_text=self._reset_hint())
        self._apply_layout_state()
        await self._render_view()

    def _reset_hint(self) -> str:
        uid, oid = self._model.current_user_id, self._model.current_object_id
        if uid is None or oid is None:
            return "Сессия сброшена. Нет пользователя или объекта."
        if self._session.can_start(uid, oid)[0]:
            return "Сессия сброшена. Нажмите s для запуска."
        user = next((user for user in self._model.user_ids if self._session.can_start(user, oid)[0]), None)
        if user is not None:
            return f"u → {user}, затем s. Сессия сброшена."
        if any(self._session.can_start(user, obj)[0] for user in self._model.user_ids for obj in self._model.object_ids):
            return "Выберите объект и роль для запуска. Сессия сброшена."
        return "Сессия сброшена. Нет доступного запуска."

    # --- Управление раскладкой и View рендер ---

    def _apply_layout_state(self) -> None:
        split = self.query_one("#main-split", Horizontal)
        left_pane = self.query_one("#left-pane", Vertical)
        right_pane = self.query_one("#right-pane", VerticalScroll)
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

    async def _render_view(self) -> None:
        uid = self._model.current_user_id
        user = self._session.users.get(uid) if uid else None
        roles = self._session.roles
        roles_str = ", ".join(roles[role].title if role in roles else role for role in sorted(user.roles)) if user else ""

        user_button = self.query_one("#btn-user", Button)
        user_button.label = Text(f"{uid} ▾" if uid is not None else "Профиль ▾")
        user_button.disabled = not self._model.user_ids
        user_button.display = not self._model.expanded_log
        user_button.tooltip = "Сменить пользователя"
        self.query_one("#btn-menu", Button).display = not self._model.expanded_log
        history = self.query_one("#btn-history", Button)
        history.label = "← Назад" if self._model.expanded_log else "История"
        self.query_one("#log-title", Label).display = self._model.expanded_log
        self.query_one("#audit-log", Log).display = self._model.expanded_log
        banner = self.query_one("#session-banner", Label)
        selection = self._model.current_object_id or "Объект не выбран"
        banner.update("Журнал сессии" if self._model.expanded_log else selection + (f" · {roles_str}" if roles_str else ""))
        status = self.query_one("#session-status", Label)
        if self._audit is not None and self._audit.error is not None:
            status.update(f"JSONL: {self._audit.pending_count} в очереди · t — повтор")
            status.set_classes("error-banner")
        else:
            status.update(self._model.status_text)
            status.set_classes("error-banner" if self._model.is_error else "ok-banner")

        table = self.query_one("#objects-table", DataTable)
        summaries = {oid: self._session.describe_object(oid) for oid in self._model.object_ids}
        with table.prevent(DataTable.RowHighlighted):
            rebuild = self._rendered_objects != self._model.object_ids
            if rebuild:
                table.clear()
            for oid, summary in summaries.items():
                state_label = summary.state_title or ("Не запущен" if summary.has_template else "Без процесса")
                if summary.is_final:
                    state_label = f"{state_label} ✓"
                if rebuild:
                    table.add_row(str(oid), state_label, key=str(oid))
                elif table.get_cell(str(oid), "state") != state_label:
                    table.update_cell(str(oid), "state", state_label, update_width=True)
            if rebuild and summaries and table.cursor_row != self._model.selected_object_idx:
                table.move_cursor(row=self._model.selected_object_idx, column=0, animate=False)
            self._rendered_objects = self._model.object_ids

        card = self.query_one("#object-card", Static)
        oid = self._model.current_object_id
        summary = summaries.get(oid) if oid is not None else None
        if summary is None:
            card.update("Нет объектов в конфигурации")
        else:
            state = summary.state_title or ("не запущен" if summary.has_template else "без собственного процесса")
            card.update(f"Объект: {summary.object_id}\nЭтап: {state}")

        await self._render_controls(uid, summary)

    def _users_for_stage(self, uid: str | None, summary: ObjectSummary) -> tuple[str, ...]:
        template = self._session.config.templates.get(summary.class_id)
        if template is None or summary.is_final:
            return ()
        state = template.states.get(summary.state_id) if summary.state_id is not None else None
        allowed = state.roles if state is not None else template.create_roles
        user = self._session.users.get(uid) if uid is not None else None
        if user is not None and not user.roles.isdisjoint(allowed):
            return ()
        return tuple(candidate.id for candidate in self._session.users.values() if not candidate.roles.isdisjoint(allowed))

    def _state_title(self, class_id: str, state_id: str | None) -> str:
        if state_id is None:
            return "не запущен"
        template = self._session.config.templates.get(class_id)
        state = template.states.get(state_id) if template is not None else None
        return state.title if state is not None else state_id

    async def _render_controls(self, uid: str | None, summary: ObjectSummary | None) -> None:
        expanded = self._model.expanded_log
        btn_start = self.query_one("#btn-start", Button)
        allowed_start, start_reason = (
            self._session.can_start(uid, summary.object_id) if uid is not None and summary is not None
            else (False, "Выберите пользователя и объект")
        )
        btn_start.disabled = not allowed_start
        btn_start.tooltip = start_reason
        template = self._session.config.templates.get(summary.class_id) if summary is not None else None
        btn_start.label = Text(f"Запустить процесс\n→ {template.initial_state.title}" if template else "Запустить процесс")
        self._suggested_users = self._users_for_stage(uid, summary) if summary is not None else ()
        start_visible = bool(summary and summary.has_template and not summary.running and not self._suggested_users)
        btn_start.display = start_visible and not expanded
        next_user = self.query_one("#btn-next-user", Button)
        suggested = bool(self._suggested_users)
        if len(self._suggested_users) == 1:
            candidate = self._session.users[self._suggested_users[0]]
            next_user.label = Text(f"Продолжить как {candidate.name}")
        else:
            next_user.label = "Выбрать пользователя для продолжения"
        next_user.display = suggested and not expanded
        self.query_one("#btn-modal", Button).disabled = summary is None

        bar = self.query_one("#actions-bar", ItemGrid)
        target = CommandTarget(uid, summary.object_id) if uid is not None and summary is not None else None
        actions = []
        if target is not None and summary is not None and summary.running:
            actions = [
                item for item in self._session.list_actions(target.user_id, target.object_id)
                if item.has_transition_from_state
            ]
        buttons = list(bar.query(ActionButton))
        expected = [(target, item.action.id) for item in actions]
        if [(button.target, button.action_id) for button in buttons] != expected:
            await bar.remove_children()
            buttons = [
                ActionButton(target, item.action.title, item.action.id, idx) for idx, item in enumerate(actions)
            ] if target is not None else []
            if buttons:
                await bar.mount(*buttons)
        for button, item in zip(buttons, actions):
            assert summary is not None
            destinations = ", ".join(self._state_title(summary.class_id, state_id) for state_id in item.target_states)
            caption = f"{item.action.title}\n→ {destinations}" if destinations else item.action.title
            button.label = Text(caption)
            button.disabled = not item.executable
            button.variant = "primary" if item.executable else "default"
            button.tooltip = Text(f"{caption}\n{item.reason}" if item.reason else caption)
        bar.display = bool(buttons) and not suggested and not expanded
        self.query_one("#session-controls", ItemGrid).display = summary is not None and not expanded
        hint = self.query_one("#next-step", Static)
        explanation = ""
        if summary is not None:
            if suggested:
                explanation = "На этом этапе действует другой пользователь."
            elif summary.is_final:
                explanation = "Процесс завершён."
            elif not summary.has_template:
                explanation = "У этого объекта нет собственного процесса."
            elif actions and not any(item.executable for item in actions):
                explanation = next((item.reason for item in actions if item.reason), "Пока нет доступных действий.")
            elif summary.running and not actions:
                explanation = "На этом этапе нет действий вручную."
        hint.update(explanation)
        hint.display = bool(explanation) and not expanded
        if self._update_parameter is not None:
            self.query_one("#btn-update", Button).disabled = (
                summary is None or uid is None or not self._scalar_parameters(summary.object_id)
            )
        if self._supports_metadata:
            self.query_one("#btn-action-meta", Button).disabled = not any(item.executable for item in actions)

    def _append_log_entry(self, entry: LogEntry) -> None:
        log_widget = self.query_one("#audit-log", Log)
        command = entry.command or {}
        if entry.entry_type == "event":
            trigger = f"event={entry.event_name}"
            actor = f"от {entry.source_object or '—'}"
        else:
            trigger = command.get("action") or command.get("type") or "command"
            actor = entry.user or "—"
        log_widget.write_line(f"[{entry.result.upper()}] {entry.object_id or '—'} · {trigger}")
        log_widget.write_line(f"  {entry.state_before or '—'} → {entry.state_after or '—'} · {actor}")
        payload = entry.to_dict()
        for key, change in payload.get("parameter_changes", {}).items():
            log_widget.write_line(f"  {key}: {_display_value(change['before'])} → {_display_value(change['after'])}")
        for key, value in payload.get("metadata", {}).items():
            log_widget.write_line(f"  {key}={value}")
        if entry.reason:
            log_widget.write_line(f"  Причина: {entry.reason}")

    def _format_entry_status(self, entry: LogEntry) -> str:
        if entry.reason:
            return f"{entry.object_id or '—'} · {entry.reason}"
        obj = self._session.objects.get(ObjectId(entry.object_id)) if entry.object_id is not None else None
        if obj is not None and entry.state_before != entry.state_after:
            before = self._state_title(obj.type.id, entry.state_before)
            after = self._state_title(obj.type.id, entry.state_after)
            return f"{before} → {after}"
        return f"{entry.object_id or '—'} · {entry.result}"


def run_tui(config_path: str | Path, *, audit_log_path: str | Path | None = None) -> None:
    session = WorkflowSession.from_yaml(config_path)
    app = WorkflowTeaApp(session, audit_log_path=audit_log_path)
    app.run()


def main() -> None:
    parser = argparse.ArgumentParser(description="Терминальный интерфейс FSM Workflow Engine")
    parser.add_argument("config", nargs="?", default="configs/sample_config.yaml", help="Путь к YAML-конфигурации")
    parser.add_argument("--audit-log", type=Path, help="Записывать команды и события в JSONL-файл")
    args = parser.parse_args()
    try:
        run_tui(args.config, audit_log_path=args.audit_log)
    except ConfigParseError as exc:
        parser.exit(2, f"Ошибка конфигурации: {exc}\n")
    except AuditPathError as exc:
        parser.exit(2, f"{exc}\n")
