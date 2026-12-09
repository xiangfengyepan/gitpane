"""[4] View: a read-only side-by-side / inline diff, or plain text (commit message)."""

from __future__ import annotations

import textwrap
from typing import Any, Literal

from rich.style import Style
from rich.text import Text
from textual.binding import Binding
from textual.geometry import Size
from textual.message import Message
from textual.scroll_view import ScrollView
from textual.strip import Strip

from .. import theme
from ..diff import Loaded, Row, change_starts, inline, side_by_side


def prepare(loaded: Loaded) -> tuple[list[Row], list[Row]]:
    """Both layouts' rows; slow for big files, so callers run it off the UI thread."""
    old, new = loaded.old or [], loaded.new or []
    return side_by_side(old, new), inline(old, new)

NUM = 5  # "1234 "
HATCH = "╱"
CONTEXT = 2


class DiffView(ScrollView, can_focus=True):
    DEFAULT_CSS = """
    DiffView { background: $background; scrollbar-size-vertical: 1; scrollbar-size-horizontal: 0; }
    """
    BINDINGS = [
        Binding("up,k", "scroll_by(-1)", show=False),
        Binding("down,j", "scroll_by(1)", show=False),
        Binding("pageup", "page(-1)", show=False),
        Binding("pagedown,space", "page(1)", show=False),
        Binding("g,home", "edge(0)", show=False),
        Binding("G,end", "edge(1)", show=False),
        Binding("left,h", "pan(-8)", show=False),
        Binding("right,l", "pan(8)", show=False),
        Binding("right_square_bracket", "change(1)", show=False),
        Binding("left_square_bracket", "change(-1)", show=False),
        Binding("v", "toggle_layout", show=False),
        Binding("e", "app.edit_in_vim", show=False),
        Binding("escape", "back", show=False),
    ]

    class LayoutChanged(Message):
        pass

    class Back(Message):
        pass

    class Moved(Message):
        """Scrolled or content changed: the visible line range may differ."""

    def __init__(self, **kw: Any) -> None:
        super().__init__(**kw)
        self.layout_mode: Literal["side", "inline"] | None = None
        self.mode: Literal["empty", "text", "diff"] = "empty"
        self.empty_text = ""
        self.text_lines: list[str] = []
        self.raw_text = ""
        self.note: str | None = None
        self.title = ""
        self._side: list[Row] = []
        self._inline: list[Row] = []
        self.x = 0
        self.hit: int | None = None  # the screen row of the last search match, shown reversed

    # ---- content ----------------------------------------------------------
    @property
    def rows(self) -> list[Row]:
        return self._side if self.layout_mode == "side" else self._inline

    def _ensure_layout(self) -> None:
        if self.layout_mode is None:
            self.layout_mode = "side" if self.app.size.width >= 120 else "inline"

    def clear(self, message: str = "") -> None:
        self.mode, self.empty_text, self.title, self.note = "empty", message, "", None
        self._reset(0)

    def show_text(self, title: str, text: str) -> None:
        self.mode, self.title, self.note = "text", title, None
        self.raw_text = text
        self._wrap()
        self._reset(len(self.text_lines))

    def _wrap(self) -> None:
        width = max(10, self.scrollable_content_region.width - 2)
        lines: list[str] = []
        for line in self.raw_text.split("\n"):
            indent = len(line) - len(line.lstrip(" "))
            lines += textwrap.wrap(line, width, subsequent_indent=" " * indent, break_long_words=True) or [""]
        self.text_lines = lines

    def show_diff(self, title: str, loaded: Loaded, rows: tuple[list[Row], list[Row]] | None = None) -> None:
        self._ensure_layout()
        self.mode, self.title, self.note = "diff", title, loaded.note
        self._side, self._inline = rows if rows is not None else prepare(loaded)
        self._reset(self._height())
        self.call_after_refresh(self._to_first_change)

    def _to_first_change(self) -> None:
        if self.mode != "diff":
            return
        offset = 1 if self.note else 0
        starts = change_starts(self.rows)
        if starts:
            self.scroll_to(y=max(0, starts[0] + offset - CONTEXT), animate=False, immediate=True)

    def _height(self) -> int:
        if self.mode == "text":
            return len(self.text_lines)
        if self.mode == "diff":
            return len(self.rows) + (1 if self.note else 0)
        return 1

    def _reset(self, height: int) -> None:
        self.x = 0
        self.hit = None
        self.virtual_size = Size(0, max(height, 1))
        self.scroll_to(y=0, animate=False, immediate=True)
        self.refresh()
        self.post_message(self.Moved())

    def watch_scroll_y(self, old_value: float, new_value: float) -> None:
        super().watch_scroll_y(old_value, new_value)
        self.post_message(self.Moved())

    def line_range(self) -> str:
        total = self._height()
        if self.mode == "empty" or total == 0:
            return ""
        top = int(self.scroll_offset.y)
        last = min(total, top + max(1, self.scrollable_content_region.height))
        return f"Lines {top + 1}–{last} of {total}"

    # ---- actions ----------------------------------------------------------
    def action_scroll_by(self, n: int) -> None:
        self.scroll_to(y=self.scroll_offset.y + n, animate=False)

    def action_page(self, n: int) -> None:
        self.scroll_to(y=self.scroll_offset.y + n * max(1, self.size.height - 1), animate=False)

    def action_edge(self, end: int) -> None:
        self.scroll_to(y=self.max_scroll_y if end else 0, animate=False)

    def action_pan(self, n: int) -> None:
        self.x = max(0, self.x + n)
        self.refresh()

    def action_change(self, step: int) -> None:
        if self.mode != "diff":
            return
        offset = 1 if self.note else 0
        starts = [s + offset for s in change_starts(self.rows)]
        here = int(self.scroll_offset.y) + CONTEXT
        if step > 0:
            target = next((s for s in starts if s > here), None)
        else:
            target = next((s for s in reversed(starts) if s < here), None)
        if target is None:
            self.app.bell()
            return
        self.scroll_to(y=max(0, target - CONTEXT), animate=False, immediate=True)

    def find(self, query: str) -> bool:
        """Scroll to the next line containing `query` (any case, wrapping) and mark it."""
        offset = 1 if self.mode == "diff" and self.note else 0
        if self.mode == "text":
            lines = self.text_lines
        elif self.mode == "diff":
            lines = [f"{r.old or ''}\0{r.new or ''}" for r in self.rows]  # \0: no match across sides
        else:
            return False
        q, n = query.lower(), len(lines)
        start = self.hit - offset if self.hit is not None else int(self.scroll_offset.y) - offset - 1
        for k in range(1, n + 1):
            i = (start + k) % n
            if q in lines[i].lower():
                self.hit = i + offset
                self.scroll_to(y=max(0, self.hit - CONTEXT), animate=False, immediate=True)
                self.refresh()
                return True
        return False

    def action_toggle_layout(self) -> None:
        self.set_layout("inline" if self.layout_mode == "side" else "side")

    def set_layout(self, layout: Literal["side", "inline"]) -> None:
        self._ensure_layout()
        if layout == self.layout_mode:
            return
        self.layout_mode = layout
        if self.mode == "diff":
            self._reset(self._height())
            self.call_after_refresh(self._to_first_change)
        self.post_message(self.LayoutChanged())

    def action_back(self) -> None:
        self.post_message(self.Back())

    def on_resize(self) -> None:
        if self.mode == "text":
            self._wrap()
        self.virtual_size = Size(0, max(self._height(), 1))

    # ---- drawing ----------------------------------------------------------
    def _strip(self, text: Text, width: int) -> Strip:
        text.truncate(width, pad=True)
        base = Style(bgcolor=theme.GROUND, color=theme.FG)
        return Strip(list(text.render(self.app.console))).apply_style(base).crop_extend(0, width, base)

    def _cut(self, s: str, width: int, style: Style | None = None) -> Text:
        """`s` panned by `self.x` characters, cropped and padded to `width` screen cells
        (wide characters such as CJK take two cells)."""
        t = Text(s.expandtabs(4)[self.x:], style=style or Style())
        t.truncate(max(0, width), pad=True)
        return t

    def render_line(self, y: int) -> Strip:
        strip = self._render_row(y)
        if self.hit is not None and int(self.scroll_offset.y) + y == self.hit:
            return strip.apply_style(Style(reverse=True))
        return strip

    def _render_row(self, y: int) -> Strip:
        width = self.scrollable_content_region.width
        row = int(self.scroll_offset.y) + y
        gray = Style(color=theme.GRAY)
        if self.mode == "empty":
            return self._strip(Text(" " + self.empty_text if y == 0 else "", style=gray), width)
        if self.mode == "text":
            if row >= len(self.text_lines):
                return self._strip(Text(""), width)
            line = self.text_lines[row]
            style = Style(color=theme.YELLOW) if row == 0 and line.startswith("commit ") else Style()
            return self._strip(Text(" ") + self._cut(line, width - 1, style), width)
        if self.note:
            if row == 0:
                return self._strip(Text(" " + self.note, style=Style(color=theme.YELLOW)), width)
            row -= 1
        rows = self.rows
        if not 0 <= row < len(rows):
            return self._strip(Text(""), width)
        r = rows[row]
        if self.layout_mode == "side":
            return self._strip(self._side_line(r, width), width)
        return self._strip(self._inline_line(r, width), width)

    def _half(self, no: int | None, text: str | None, kind: str, width: int, old: bool) -> Text:
        tw = max(0, width - NUM)
        if no is None:
            return Text(" " * NUM, style=Style(color=theme.GRAY)) + Text(HATCH * tw, style=Style(color="#2c2e40"))
        bg = None
        if kind == "changed" or kind == ("removed" if old else "added"):
            bg = theme.REMOVED_BG if old else theme.ADDED_BG
        num = Text(f"{no:>4} ", style=Style(color=theme.GRAY, bgcolor=bg))
        return num + self._cut(text or "", tw, Style(bgcolor=bg))

    def _side_line(self, r: Row, width: int) -> Text:
        left_w = (width - 1) // 2
        right_w = width - 1 - left_w
        return (
            self._half(r.old_no, r.old, r.kind, left_w, True)
            + Text("│", style=Style(color="#2c2e40"))
            + self._half(r.new_no, r.new, r.kind, right_w, False)
        )

    def _inline_line(self, r: Row, width: int) -> Text:
        bg = {"removed": theme.REMOVED_BG, "added": theme.ADDED_BG}.get(r.kind)
        sign = {"removed": "-", "added": "+"}.get(r.kind, " ")
        o = f"{r.old_no:>4}" if r.old_no else "    "
        n = f"{r.new_no:>4}" if r.new_no else "    "
        text = r.old if r.kind == "removed" else r.new
        tw = max(0, width - 11)
        nums = Text(f"{o} {n} ", style=Style(color=theme.GRAY, bgcolor=bg))
        sign_t = Text(sign, style=Style(color=theme.RED if sign == "-" else theme.GREEN, bgcolor=bg))
        return nums + sign_t + Text(" ", style=Style(bgcolor=bg)) + self._cut(text or "", tw - 1, Style(bgcolor=bg))
