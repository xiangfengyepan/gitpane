"""A keyboard/mouse list of one-line rows with a left part and a right-aligned part."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from rich.segment import Segment
from rich.style import Style
from rich.text import Text
from textual import events
from textual.binding import Binding
from textual.geometry import Size
from textual.message import Message
from textual.scroll_view import ScrollView
from textual.strip import Strip

from .. import theme


@dataclass
class Item:
    id: str
    left: Text
    right: Text = field(default_factory=Text)
    data: Any = None
    selectable: bool = True


class RowList(ScrollView, can_focus=True):
    DEFAULT_CSS = """
    RowList { background: $background; scrollbar-size-vertical: 1; scrollbar-size-horizontal: 0; }
    """
    BINDINGS = [
        Binding("up,k", "move(-1)", show=False),
        Binding("down,j", "move(1)", show=False),
        Binding("pageup", "page(-1)", show=False),
        Binding("pagedown", "page(1)", show=False),
        Binding("home", "jump(0)", show=False),
        Binding("end", "jump(-1)", show=False),
    ]

    class Highlighted(Message):
        def __init__(self, rowlist: "RowList", item: Item | None) -> None:
            super().__init__()
            self.rowlist = rowlist
            self.item = item

    class Clicked(Message):
        def __init__(self, rowlist: "RowList", item: Item) -> None:
            super().__init__()
            self.rowlist = rowlist
            self.item = item

    class Scrolled(Message):
        def __init__(self, rowlist: "RowList") -> None:
            super().__init__()
            self.rowlist = rowlist

    def __init__(self, empty: str = "", **kw: Any) -> None:
        super().__init__(**kw)
        self.items: list[Item] = []
        self.cursor = 0
        self.empty = empty

    # ---- data -------------------------------------------------------------
    @property
    def current(self) -> Item | None:
        if 0 <= self.cursor < len(self.items):
            return self.items[self.cursor]
        return None

    def set_items(self, items: list[Item], keep: str | None = None, empty: str | None = None) -> None:
        old = self.current
        want = keep if keep is not None else (old.id if old else None)
        self.items = items
        if empty is not None:
            self.empty = empty
        idx = next((i for i, it in enumerate(items) if it.id == want), None)
        if idx is None:
            idx = min(self.cursor, len(items) - 1)
        self.cursor = max(0, idx)
        self._skip_unselectable(1)
        self.virtual_size = Size(0, len(items))
        self._scroll_into_view()
        self.refresh()
        new = self.current
        if (old.id if old else None) != (new.id if new else None) or old is not new:
            self.post_message(self.Highlighted(self, new))

    def _skip_unselectable(self, step: int) -> None:
        n = len(self.items)
        if not n:
            return
        i = self.cursor
        while 0 <= i < n and not self.items[i].selectable:
            i += step
        if not 0 <= i < n:
            i = self.cursor
            while 0 <= i < n and not self.items[i].selectable:
                i -= step
        if 0 <= i < n:
            self.cursor = i

    def select(self, index: int) -> None:
        if not self.items:
            return
        index = max(0, min(index, len(self.items) - 1))
        before = self.cursor
        self.cursor = index
        self._skip_unselectable(1 if index >= before else -1)
        self._scroll_into_view()
        self.refresh()
        if self.cursor != before:
            self.post_message(self.Highlighted(self, self.current))

    def find(self, query: str) -> bool:
        """Select the next row after the cursor (wrapping) whose text contains `query`, any case."""
        q, n = query.lower(), len(self.items)
        for k in range(1, n + 1):
            i = (self.cursor + k) % n
            it = self.items[i]
            if it.selectable and q in f"{it.left.plain} {it.right.plain}".lower():
                self.select(i)
                return True
        return False

    def _scroll_into_view(self) -> None:
        h = max(1, self.scrollable_content_region.height)
        top = int(self.scroll_offset.y)
        if self.cursor < top:
            self.scroll_to(y=self.cursor, animate=False, immediate=True)
        elif self.cursor >= top + h:
            self.scroll_to(y=self.cursor - h + 1, animate=False, immediate=True)

    # ---- actions ----------------------------------------------------------
    def action_move(self, step: int) -> None:
        n = len(self.items)
        i = self.cursor + step
        while 0 <= i < n and not self.items[i].selectable:
            i += step
        if 0 <= i < n:
            self.select(i)

    def action_page(self, step: int) -> None:
        h = max(1, self.scrollable_content_region.height - 1)
        self.select(self.cursor + step * h)

    def action_jump(self, where: int) -> None:
        self.select(len(self.items) - 1 if where < 0 else 0)

    def on_click(self, event: events.Click) -> None:
        row = int(self.scroll_offset.y) + event.y
        if 0 <= row < len(self.items) and self.items[row].selectable:
            self.select(row)
            self.post_message(self.Clicked(self, self.items[row]))

    def watch_scroll_y(self, old_value: float, new_value: float) -> None:
        super().watch_scroll_y(old_value, new_value)
        self.post_message(self.Scrolled(self))

    def on_resize(self, event: events.Resize) -> None:
        self.virtual_size = Size(0, len(self.items))

    def on_focus(self) -> None:
        self.refresh()

    def on_blur(self) -> None:
        self.refresh()

    # ---- drawing ----------------------------------------------------------
    def render_line(self, y: int) -> Strip:
        width = self.scrollable_content_region.width
        row = int(self.scroll_offset.y) + y
        base = Style(bgcolor=theme.GROUND, color=theme.FG)
        if not self.items:
            if y == 0 and self.empty:
                t = Text(" " + self.empty, style=Style(color=theme.GRAY))
                t.truncate(width, overflow="ellipsis", pad=True)
                return Strip(list(t.render(self.app.console))).apply_style(base)
            return Strip.blank(width, base)
        if row >= len(self.items):
            return Strip.blank(width, base)
        it = self.items[row]
        right = it.right.copy()
        right_w = min(right.cell_len, max(0, width - 4))
        left = Text(" ") + it.left
        left.truncate(max(0, width - right_w - (2 if right_w else 1)), overflow="ellipsis", pad=True)
        line = left
        if right_w:
            right.truncate(right_w)
            line = left + Text(" ") + right + Text(" ")
        line.truncate(width, pad=True)
        if row == self.cursor:
            bg = theme.SELECTION if self.has_focus else theme.SELECTION_IDLE
            line.stylize(Style(bgcolor=bg, bold=self.has_focus))
        segments = list(line.render(self.app.console))
        return Strip(segments).apply_style(base).crop_extend(0, width, base)


__all__ = ["Item", "RowList", "Segment"]
