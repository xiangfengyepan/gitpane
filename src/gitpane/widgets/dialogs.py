"""Confirmation and text-input dialogs."""

from __future__ import annotations

from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical
from textual.screen import ModalScreen
from textual.widgets import Button, Input, Label


class ConfirmDialog(ModalScreen[bool]):
    BINDINGS = [Binding("escape", "cancel", show=False)]

    def __init__(self, title: str, body: str, ok_label: str = "Confirm", danger: bool = False) -> None:
        super().__init__(classes="danger" if danger else "")
        self.title_text = title
        self.body = body
        self.ok_label = ok_label

    def compose(self) -> ComposeResult:
        with Vertical(id="dlg"):
            yield Label(self.title_text, id="dlg-title")
            yield Label(self.body, id="dlg-body")
            with Horizontal(id="dlg-buttons"):
                yield Button("Cancel · esc", id="no", compact=True)
                yield Button(f"{self.ok_label} · enter", id="ok", compact=True)

    def on_mount(self) -> None:
        self.query_one("#ok", Button).focus()

    def on_button_pressed(self, event: Button.Pressed) -> None:
        self.dismiss(event.button.id == "ok")

    def action_cancel(self) -> None:
        self.dismiss(False)


class InputDialog(ModalScreen[str | None]):
    BINDINGS = [Binding("escape", "cancel", show=False)]

    def __init__(self, title: str, placeholder: str, ok_label: str = "OK") -> None:
        super().__init__()
        self.title_text = title
        self.placeholder = placeholder
        self.ok_label = ok_label

    def compose(self) -> ComposeResult:
        with Vertical(id="dlg"):
            yield Label(self.title_text, id="dlg-title")
            yield Input(placeholder=self.placeholder, id="dlg-input", compact=True)
            yield Label("", id="dlg-error")
            with Horizontal(id="dlg-buttons"):
                yield Button("Cancel · esc", id="no", compact=True)
                yield Button(f"{self.ok_label} · enter", id="ok", compact=True)

    def on_mount(self) -> None:
        self.query_one(Input).focus()

    def _submit(self) -> None:
        value = self.query_one(Input).value.strip()
        if not value:
            self.query_one("#dlg-error", Label).update("Enter a value")
            self.query_one(Input).focus()
            return
        self.dismiss(value)

    def on_input_submitted(self, event: Input.Submitted) -> None:
        self._submit()

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "ok":
            self._submit()
        else:
            self.dismiss(None)

    def action_cancel(self) -> None:
        self.dismiss(None)
