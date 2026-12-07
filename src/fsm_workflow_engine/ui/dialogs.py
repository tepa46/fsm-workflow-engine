from __future__ import annotations

import json
from collections.abc import Callable, Mapping
from decimal import Decimal, InvalidOperation
from typing import Generic, TypeVar

from rich.text import Text
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import ItemGrid, VerticalScroll
from textual.screen import ModalScreen
from textual.widgets import Button, Input, Label, Select, Static

from ..domain.objects import DECIMAL, INTEGER, STRING, Type

T = TypeVar("T")


class SelectionModal(ModalScreen[str | None]):
    BINDINGS = [Binding("escape", "cancel", "Отмена")]
    CSS = """
    SelectionModal {
        align: center middle;
    }
    #selection-dialog {
        width: 90%;
        max-width: 62;
        height: auto;
        max-height: 95%;
        padding: 1 2;
        background: $surface;
        border: heavy $accent;
    }
    #selection-dialog Button {
        width: 100%;
        min-width: 0;
        text-wrap: wrap;
    }
    """

    def __init__(
        self, title: str, options: list[tuple[str, str]], *, prefix: str, selected: str | None = None,
    ) -> None:
        super().__init__()
        self._title = title
        self._options = {f"{prefix}-{idx}": (value, label) for idx, (value, label) in enumerate(options)}
        self._selected = selected

    def compose(self) -> ComposeResult:
        with VerticalScroll(id="selection-dialog"):
            yield Label(self._title, markup=False)
            for button_id, (value, label) in self._options.items():
                yield Button(Text(label), id=button_id, variant="primary" if value == self._selected else "default")
            yield Button("Закрыть", id="selection-close")

    def on_button_pressed(self, event: Button.Pressed) -> None:
        button_id = event.button.id
        option = self._options.get(button_id) if button_id is not None else None
        if option is not None:
            self.dismiss(option[0])
        elif button_id == "selection-close":
            self.action_cancel()

    def action_cancel(self) -> None:
        self.dismiss(None)


class ChoiceInputModal(ModalScreen["tuple[str, T] | None"], Generic[T]):
    BINDINGS = [Binding("escape", "cancel", "Отмена")]
    CSS = """
    ChoiceInputModal {
        align: center middle;
    }
    #input-dialog {
        width: 90%;
        max-width: 90;
        height: auto;
        max-height: 95%;
        padding: 1 2;
        background: $surface;
        border: heavy $accent;
    }
    #input-dialog-title {
        text-style: bold;
    }
    #input-dialog-error {
        color: $error;
    }
    #input-dialog-buttons {
        height: auto;
        grid-gutter: 0 1;
    }
    #input-dialog-buttons Button {
        width: 100%;
        min-width: 0;
        text-wrap: wrap;
    }
    """

    def __init__(
        self,
        title: str,
        hint: str,
        choices: list[tuple[str, str]],
        initial: Mapping[str, str],
        parse: Callable[[str, str], T],
        *,
        submit_label: str,
    ) -> None:
        super().__init__()
        self._title = title
        self._hint = hint
        self._choices = choices
        self._selected = choices[0][1]
        self._initial = initial
        self._parse = parse
        self._submit_label = submit_label

    def compose(self) -> ComposeResult:
        with VerticalScroll(id="input-dialog"):
            yield Label(self._title, id="input-dialog-title", markup=False)
            yield Select(
                [(Text(label), key) for label, key in self._choices],
                value=self._selected, allow_blank=False, id="input-dialog-choice",
            )
            yield Label(self._hint, markup=False)
            yield Input(self._initial.get(self._selected, ""), id="input-dialog-value")
            yield Static("", id="input-dialog-error", markup=False)
            with ItemGrid(id="input-dialog-buttons", min_column_width=14):
                yield Button(self._submit_label, variant="primary", id="input-dialog-submit")
                yield Button("Отмена", id="input-dialog-cancel")

    def on_select_changed(self, event: Select.Changed) -> None:
        if isinstance(event.value, str) and event.value != self._selected:
            self._selected = event.value
            self.query_one("#input-dialog-value", Input).value = self._initial.get(self._selected, "")
            self.query_one("#input-dialog-error", Static).update("")

    def on_input_submitted(self, event: Input.Submitted) -> None:
        self._submit(event.value)

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "input-dialog-submit":
            self._submit(self.query_one("#input-dialog-value", Input).value)
        elif event.button.id == "input-dialog-cancel":
            self.action_cancel()

    def action_cancel(self) -> None:
        self.dismiss(None)

    def _submit(self, raw: str) -> None:
        try:
            result = self._parse(self._selected, raw)
        except ValueError as exc:
            self.query_one("#input-dialog-error", Static).update(str(exc))
        else:
            self.dismiss((self._selected, result))


def parse_scalar(parameter_type: Type, raw: str) -> str | int | Decimal:
    if parameter_type == STRING:
        return raw
    if parameter_type == INTEGER:
        try:
            return int(raw)
        except ValueError as exc:
            raise ValueError("Введите целое число, например 12") from exc
    if parameter_type == DECIMAL:
        try:
            result = Decimal(raw)
        except InvalidOperation as exc:
            raise ValueError("Введите десятичное число через точку, например 1.1") from exc
        if not result.is_finite():
            raise ValueError("Число должно быть конечным")
        return result
    raise ValueError("Этот тип параметра нельзя изменить в TUI")


def parse_action_metadata(raw: str) -> dict[str, str]:
    try:
        data = json.loads(raw) if raw.strip() else {}
    except json.JSONDecodeError as exc:
        raise ValueError('Введите JSON-объект, например {"comment":"Проверено"}') from exc
    if not isinstance(data, dict) or not all(isinstance(value, str) for value in data.values()):
        raise ValueError("Ключи и значения метаданных должны быть строками")
    return data
