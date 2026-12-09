"""[4] View: a read-only side-by-side / inline diff, or plain text (commit message).

A diff goes through three steps: rows (one per aligned line pair, from diff.py), items
(rows plus folds that stand for runs of unchanged rows, and the note) and visual lines
(an item takes several when long lines wrap). Scrolling, search and the change map on the
right all count in visual lines."""

from __future__ import annotations

import math
import re
import textwrap
from dataclasses import dataclass
from typing import Any, Literal

from rich.cells import cell_len
from rich.style import Style
from rich.text import Text
from textual import events, work
from textual.binding import Binding
from textual.geometry import Size
from textual.message import Message
from textual.scroll_view import ScrollView
from textual.strip import Strip
from textual.worker import get_current_worker

from .. import theme
from ..diff import TAB, Loaded, Row, inline, side_by_side
from ..highlight import highlight, lexer_for


@dataclass
class Prepared:
    side: list[Row]
    inline: list[Row]
    old_hl: list[Text] | None  # syntax colours, one Text per line of each version
    new_hl: list[Text] | None
    old: list[str]  # the lines with tabs expanded, for the sticky header
    new: list[str]


def prepare(loaded: Loaded, path: str = "", ignore_ws: bool = False) -> Prepared:
    """Both layouts' rows and the syntax colours; slow for big files, so callers run it off the UI thread."""
    old, new = loaded.old or [], loaded.new or []
    so, sn = [s.expandtabs(TAB) for s in old], [s.expandtabs(TAB) for s in new]
    lexer = lexer_for(path) if path else None
    return Prepared(
        side_by_side(old, new, ignore_ws), inline(old, new, ignore_ws), highlight(so, lexer), highlight(sn, lexer), so, sn
    )


NUM = 5  # "1234 "
INLINE_GUTTER = 12  # "1234 1234 + "
HATCH = "╱"
CONTEXT = 2  # lines kept above a change or a match when jumping to it
FOLD_CONTEXT = 3  # unchanged lines kept visible around each change
FOLD_MIN = 4  # a run is folded only if it hides at least this many lines
RULER = 2  # the change map on the right: removed lines in the left column, added in the right
MIN_HALF = NUM + 6  # narrowest a side of the side-by-side layout may be dragged
PAN = 8
WHEEL_PAN = 4
DIVIDER = "#2c2e40"
THUMB = "#3b3e55"  # the stylesheet's scrollbar colour
WORD_BG = {True: theme.REMOVED_WORD_BG, False: theme.ADDED_WORD_BG}
LINE_BG = {True: theme.REMOVED_BG, False: theme.ADDED_BG}

Item = tuple  # ("note",) | ("row", index) | ("fold", start, end): rows[start:end] hidden

# A line that opens a scope: definitions in common languages, or a line ending in "{" or ":".
SCOPE_RE = re.compile(
    r"\s*(?:(?:export|public|private|protected|static|async|abstract|final|override|pub|def|class|function|func|fn"
    r"|interface|struct|enum|impl|trait|module|namespace|object|record)\b|.*[{:]\s*$)"
)
HEADING_RE = re.compile(r"(#{1,6})\s")
COMMENT_START = ("#", "//", "/*", "*", "--", ";", "<!--")


def _indent(s: str) -> int:
    return len(s) - len(s.lstrip(" "))


def scope_chain(lines: list[str], idx: int, markdown: bool = False) -> list[str]:
    """The headers of the scopes line `idx` sits in, outermost first: for code, the nearest
    less-indented lines above it that open a scope; for Markdown, the headings above it."""
    if not 0 <= idx < len(lines):
        return []
    chain: list[str] = []
    if markdown:
        level = 7
        for i in range(idx - 1, -1, -1):
            m = HEADING_RE.match(lines[i])
            if m and len(m[1]) < level:
                chain.append(lines[i].strip())
                level = len(m[1])
                if level == 1:
                    break
        return chain[::-1]
    here = lines[idx]
    cur = _indent(here) if here.strip() else 10**9
    for i in range(idx - 1, -1, -1):
        s = lines[i]
        stripped = s.strip()
        if not stripped or stripped.startswith(COMMENT_START):
            continue
        ind = _indent(s)
        if ind < cur and SCOPE_RE.match(s):
            chain.append(stripped)
            cur = ind
            if ind == 0:
                break
    return chain[::-1]


def breaks(s: str, width: int) -> list[int]:
    """Where each wrapped piece of `s` starts (character offsets), `width` cells per piece."""
    width = max(1, width)
    if s.isascii():
        return list(range(0, max(1, len(s)), width))
    out, used = [0], 0
    for i, ch in enumerate(s):
        w = cell_len(ch)
        if used + w > width and used:
            out.append(i)
            used = 0
        used += w
    return out


class DiffView(ScrollView, can_focus=True):
    DEFAULT_CSS = """
    DiffView { background: $background; scrollbar-size-vertical: 0; scrollbar-size-horizontal: 0; }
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
        Binding("z", "toggle_unchanged", show=False),
        Binding("i", "toggle_whitespace", show=False),
        Binding("w", "toggle_wrap", show=False),
        Binding("enter", "open_fold", show=False),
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
        # Options that last for the whole session, like VS Code's diff editor settings.
        self.hide_unchanged = True
        self.ignore_ws = False
        self.wrap = False
        self.split = 0.5  # the old side's share of the side-by-side width
        self._loaded: Loaded | None = None
        self._path = ""
        self._prep = Prepared([], [], None, None, [], [])
        self._gen = 0
        self.opened: set[int] = set()  # folds opened by the user, by their first row
        self.items: list[Item] = []
        self.vlines: list[tuple[int, int]] = []  # (item index, wrapped piece)
        self._row_vl: dict[int, int] = {}
        self._changes: list[int] = []
        self._max = (0, 0)  # widest old / new line, in cells
        self._hbar = False
        self.x_old = 0
        self.x_new = 0  # inline and text use this one
        self.hit: int | None = None  # the visual line of the last search match, shown reversed
        self._hit_row: int | None = None
        self._drag: str | None = None
        self._hover_div = False
        self._version = 0  # bumped by every _rebuild, so the change map knows when to redo itself
        self._ruler_key: tuple[Any, ...] = ()
        self._ruler: tuple[list[bool], list[bool]] = ([], [])

    # ---- content ----------------------------------------------------------
    @property
    def rows(self) -> list[Row]:
        return self._prep.side if self.layout_mode == "side" else self._prep.inline

    def _ensure_layout(self) -> None:
        if self.layout_mode is None:
            self.layout_mode = "side" if self.app.size.width >= 120 else "inline"

    def clear(self, message: str = "") -> None:
        self._gen += 1
        self.mode, self.empty_text, self.title, self.note = "empty", message, "", None
        self._reset(1)

    def show_text(self, title: str, text: str) -> None:
        self._gen += 1
        self.mode, self.title, self.note = "text", title, None
        self.raw_text = text
        self._wrap_text()
        self._reset(len(self.text_lines))

    def _wrap_text(self) -> None:
        width = max(10, self._content_w() - 2)
        lines: list[str] = []
        for line in self.raw_text.split("\n"):
            indent = len(line) - len(line.lstrip(" "))
            lines += textwrap.wrap(line, width, subsequent_indent=" " * indent, break_long_words=True) or [""]
        self.text_lines = lines

    def show_diff(self, title: str, loaded: Loaded, prep: Prepared | None = None, path: str = "") -> None:
        self._ensure_layout()
        self._gen += 1
        self.mode, self.title, self.note = "diff", title, loaded.note
        self._loaded, self._path = loaded, path
        self._prep = prep if prep is not None else prepare(loaded, path, self.ignore_ws)
        self.opened = set()
        self._reset(0)
        self._rebuild(keep=False)
        self.call_after_refresh(self._to_first_change)

    def _to_first_change(self) -> None:
        if self.mode == "diff" and self._changes:
            self.scroll_to(y=max(0, self._changes[0] - CONTEXT), animate=False, immediate=True)

    def _reset(self, height: int) -> None:
        self.x_old = self.x_new = 0
        self.hit = self._hit_row = None
        self._hbar = False
        self.virtual_size = Size(0, max(height, 1))
        self.scroll_to(y=0, animate=False, immediate=True)
        self.refresh()
        self.post_message(self.Moved())

    # ---- geometry -----------------------------------------------------------
    def _content_w(self) -> int:
        return max(1, self.scrollable_content_region.width - RULER)

    def _view_h(self) -> int:
        return max(1, self.scrollable_content_region.height - (1 if self._hbar else 0))

    def _halves(self, width: int) -> tuple[int, int]:
        avail = max(0, width - 1)
        if avail < 2 * MIN_HALF:
            left = avail // 2
        else:
            left = max(MIN_HALF, min(avail - MIN_HALF, round(avail * self.split)))
        return left, avail - left

    def _text_widths(self, width: int) -> tuple[int, int]:
        if self.layout_mode == "side":
            lw, rw = self._halves(width)
            return max(1, lw - NUM), max(1, rw - NUM)
        tw = max(1, width - INLINE_GUTTER)
        return tw, tw

    # ---- items and visual lines ------------------------------------------------
    def _rebuild(self, keep: bool = True) -> None:
        """Recompute folds, wrapping and the change list, keeping the top line in place."""
        if self.mode != "diff":
            return
        anchor = self._top_row() if keep else None
        rows = self.rows
        items: list[Item] = [("note",)] if self.note else []
        n, i = len(rows), 0
        while i < n:
            if rows[i].kind != "same":
                items.append(("row", i))
                i += 1
                continue
            j = i
            while j < n and rows[j].kind == "same":
                j += 1
            a = i + (FOLD_CONTEXT if i > 0 else 0)
            b = j - (FOLD_CONTEXT if j < n else 0)
            if self.hide_unchanged and b - a >= FOLD_MIN and a not in self.opened:
                items += [("row", k) for k in range(i, a)] + [("fold", a, b)] + [("row", k) for k in range(b, j)]
            else:
                items += [("row", k) for k in range(i, j)]
            i = j
        self.items = items
        width = self._content_w()
        tw_old, tw_new = self._text_widths(width)
        side = self.layout_mode == "side"
        vlines: list[tuple[int, int]] = []
        row_vl: dict[int, int] = {}
        changes: list[int] = []
        prev_changed = False
        for idx, it in enumerate(items):
            if it[0] != "row":
                vlines.append((idx, 0))
                prev_changed = False
                continue
            r = rows[it[1]]
            row_vl[it[1]] = len(vlines)
            changed = r.kind != "same"
            if changed and not prev_changed:
                changes.append(len(vlines))
            prev_changed = changed
            parts = 1
            if self.wrap:
                if side:
                    parts = max(len(breaks(r.old or "", tw_old)), len(breaks(r.new or "", tw_new)))
                else:
                    text = r.old if r.kind == "removed" else r.new
                    parts = len(breaks(text or "", tw_new))
            vlines += [(idx, p) for p in range(parts)]
        self.vlines, self._row_vl, self._changes = vlines, row_vl, changes
        self._version += 1
        self._max = (
            max((cell_len(r.old) for r in rows if r.old), default=0),
            max((cell_len(r.new) for r in rows if r.new), default=0),
        )
        if side:
            self._hbar = not self.wrap and (self._max[0] > tw_old or self._max[1] > tw_new)
        else:
            self._hbar = not self.wrap and max(self._max) > tw_new
        self.x_old, self.x_new = self._clamp_x(self.x_old, True), self._clamp_x(self.x_new, False)
        self.virtual_size = Size(0, max(1, len(vlines) + (1 if self._hbar else 0)))
        if anchor is not None and anchor in self._row_vl:
            self.scroll_to(y=self._row_vl[anchor], animate=False, immediate=True)
        self.refresh()
        self.post_message(self.Moved())

    def _top_row(self) -> int | None:
        top = int(self.scroll_offset.y)
        for v in range(top, min(len(self.vlines), top + 50)):
            it = self.items[self.vlines[v][0]]
            if it[0] == "row":
                return it[1]
            if it[0] == "fold":
                return it[2] if it[2] < len(self.rows) else None
        return None

    def _clamp_x(self, x: int, old: bool) -> int:
        tw_old, tw_new = self._text_widths(self._content_w())
        if self.layout_mode == "side":
            most = self._max[0] - tw_old if old else self._max[1] - tw_new
        else:
            most = max(self._max) - tw_new
        return max(0, min(x, most))

    def _height(self) -> int:
        if self.mode == "text":
            return len(self.text_lines)
        if self.mode == "diff":
            return len(self.vlines)
        return 1

    def watch_scroll_y(self, old_value: float, new_value: float) -> None:
        super().watch_scroll_y(old_value, new_value)
        self.post_message(self.Moved())

    def line_range(self) -> str:
        """The file lines on screen, e.g. "Lines 10–40 of 200" (the newer version's numbers)."""
        if self.mode == "empty":
            return ""
        top = int(self.scroll_offset.y)
        if self.mode == "text":
            total = len(self.text_lines)
            last = min(total, top + self._view_h())
            return f"Lines {top + 1}–{last} of {total}" if total else ""
        rows, nos = self.rows, []
        for v in range(top, min(len(self.vlines), top + self._view_h())):
            it = self.items[self.vlines[v][0]]
            ks = [it[1]] if it[0] == "row" else [it[1], it[2] - 1] if it[0] == "fold" else []
            nos += [n for k in ks for n in ((rows[k].new_no or rows[k].old_no),) if n]
        total = len(self._prep.new) or len(self._prep.old)
        return f"Lines {min(nos)}–{max(nos)} of {total}" if nos else ""

    # ---- actions ----------------------------------------------------------
    def action_scroll_by(self, n: int) -> None:
        self.scroll_to(y=self.scroll_offset.y + n, animate=False)

    def action_page(self, n: int) -> None:
        self.scroll_to(y=self.scroll_offset.y + n * max(1, self._view_h() - 1), animate=False)

    def action_edge(self, end: int) -> None:
        self.scroll_to(y=self.max_scroll_y if end else 0, animate=False)

    def action_pan(self, n: int) -> None:
        if self.mode == "text":
            self.x_new = max(0, self.x_new + n)
        elif not self.wrap:
            self.x_old, self.x_new = self._clamp_x(self.x_old + n, True), self._clamp_x(self.x_new + n, False)
        self.refresh()

    def pan_side(self, old: bool, n: int) -> None:
        if self.mode != "diff" or self.wrap:
            return
        if old and self.layout_mode == "side":
            self.x_old = self._clamp_x(self.x_old + n, True)
        else:
            self.x_new = self._clamp_x(self.x_new + n, False)
        self.refresh()

    def action_change(self, step: int) -> None:
        if self.mode != "diff":
            return
        here = int(self.scroll_offset.y) + CONTEXT
        if step > 0:
            target = next((s for s in self._changes if s > here), None)
        else:
            target = next((s for s in reversed(self._changes) if s < here), None)
        if target is None:
            self.app.bell()
            return
        self.scroll_to(y=max(0, target - CONTEXT), animate=False, immediate=True)

    def action_toggle_unchanged(self) -> None:
        self.hide_unchanged = not self.hide_unchanged
        self.opened = set()
        self._rebuild()
        self.app.say("Unchanged regions hidden" if self.hide_unchanged else "Unchanged regions shown")  # type: ignore[attr-defined]

    def action_toggle_wrap(self) -> None:
        self.wrap = not self.wrap
        self._rebuild()
        self.app.say("Lines wrap" if self.wrap else "Lines don't wrap")  # type: ignore[attr-defined]

    def action_toggle_whitespace(self) -> None:
        self.ignore_ws = not self.ignore_ws
        self.app.say("Whitespace at line ends ignored" if self.ignore_ws else "Whitespace compared")  # type: ignore[attr-defined]
        if self.mode == "diff" and self._loaded is not None:
            self._reprepare(self._loaded, self._path, self.ignore_ws, self._gen)

    @work(thread=True, exclusive=True, group="view-prep")
    def _reprepare(self, loaded: Loaded, path: str, ignore_ws: bool, gen: int) -> None:
        prep = prepare(loaded, path, ignore_ws)
        if not get_current_worker().is_cancelled:
            self.app.call_from_thread(self._reprepared, prep, gen)

    def _reprepared(self, prep: Prepared, gen: int) -> None:
        if gen != self._gen or self.mode != "diff":
            return  # another file is showing by now
        self._prep = prep
        self.opened = set()
        self.hit = self._hit_row = None
        self._rebuild()

    def open_fold(self, item_index: int) -> None:
        it = self.items[item_index]
        if it[0] == "fold":
            self.opened.add(it[1])
            self._rebuild()

    def action_open_fold(self) -> None:
        top = int(self.scroll_offset.y)
        for v in range(top, min(len(self.vlines), top + self._view_h())):
            if self.items[self.vlines[v][0]][0] == "fold":
                self.open_fold(self.vlines[v][0])
                return
        self.app.bell()

    def find(self, query: str) -> bool:
        """Scroll to the next line containing `query` (any case, wrapping) and mark it.
        A match inside a folded region opens the fold."""
        q = query.lower()
        if self.mode == "text":
            lines, n = self.text_lines, len(self.text_lines)
            start = self.hit if self.hit is not None else int(self.scroll_offset.y) - 1
            for k in range(1, n + 1):
                i = (start + k) % n
                if q in lines[i].lower():
                    self.hit = i
                    self.scroll_to(y=max(0, i - CONTEXT), animate=False, immediate=True)
                    self.refresh()
                    return True
            return False
        if self.mode != "diff":
            return False
        rows = self.rows
        n = len(rows)
        start = self._hit_row if self._hit_row is not None else (self._top_row() or 0) - 1
        for k in range(1, n + 1):
            i = (start + k) % n
            r = rows[i]
            if q in f"{r.old or ''}\0{r.new or ''}".lower():  # \0: no match across sides
                if i not in self._row_vl:  # folded away
                    fold = next(it for it in self.items if it[0] == "fold" and it[1] <= i < it[2])
                    self.opened.add(fold[1])
                    self._rebuild()
                self._hit_row, self.hit = i, self._row_vl[i]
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
            self.opened = set()
            self._reset(0)
            self._rebuild(keep=False)
            self.call_after_refresh(self._to_first_change)
        self.post_message(self.LayoutChanged())

    def action_back(self) -> None:
        self.post_message(self.Back())

    def on_resize(self) -> None:
        if self.mode == "text":
            self._wrap_text()
            self.virtual_size = Size(0, max(len(self.text_lines), 1))
        elif self.mode == "diff":
            self._rebuild()

    # ---- mouse ------------------------------------------------------------
    def _divider_x(self) -> int | None:
        if self.mode != "diff" or self.layout_mode != "side":
            return None
        return self._halves(self._content_w())[0]

    def on_mouse_down(self, event: events.MouseDown) -> None:
        if event.button != 1:
            return
        x, y = event.x, event.y
        h = self.scrollable_content_region.height
        if x >= self._content_w():
            self._drag = "ruler"
        elif self._hbar and y == h - 1:
            self._drag = "hbar"
        elif x == self._divider_x():
            self._drag = "split"
        else:
            return
        self.capture_mouse()
        self._drag_to(x, y)
        event.stop()

    def on_mouse_move(self, event: events.MouseMove) -> None:
        if self._drag:
            self._drag_to(event.x, event.y)
            return
        hover = event.x == self._divider_x()
        if hover != self._hover_div:
            self._hover_div = hover
            self.refresh()

    def on_mouse_up(self, event: events.MouseUp) -> None:
        if self._drag:
            self._drag = None
            self.release_mouse()
            self.refresh()
            event.stop()

    def on_leave(self, event: events.Leave) -> None:
        if self._hover_div:
            self._hover_div = False
            self.refresh()

    def _drag_to(self, x: int, y: int) -> None:
        if self._drag == "ruler":
            h = max(1, self.scrollable_content_region.height)
            total = self._height()
            self.scroll_to(y=max(0, (y + 0.5) * total / h - self._view_h() / 2), animate=False, immediate=True)
        elif self._drag == "split":
            avail = self._content_w() - 1
            if avail > 0:
                self.split = max(0.0, min(1.0, x / avail))
                self._rebuild()
        elif self._drag == "hbar":
            self._hbar_to(x)

    def _bar_spans(self) -> list[tuple[bool, int, int]]:
        """(old side?, first column, width) of each horizontal scrollbar's track."""
        width = self._content_w()
        if self.layout_mode == "side":
            lw, rw = self._halves(width)
            return [(True, NUM, lw - NUM), (False, lw + 1 + NUM, rw - NUM)]
        return [(False, INLINE_GUTTER, width - INLINE_GUTTER)]

    def _widest(self, old: bool) -> int:
        if self.layout_mode != "side":
            return max(self._max)
        return self._max[0] if old else self._max[1]

    def _hbar_to(self, x: int) -> None:
        for old, start, tw in self._bar_spans():
            if not start - NUM <= x < start + tw:
                continue
            most = self._widest(old) - tw
            if most <= 0:
                return
            thumb = max(1, tw * tw // self._widest(old))
            frac = (x - start - thumb / 2) / max(1, tw - thumb)
            value = round(max(0.0, min(1.0, frac)) * most)
            if old:
                self.x_old = value
            else:
                self.x_new = value
            self.refresh()
            return

    def on_click(self, event: events.Click) -> None:
        if event.x == self._divider_x() and event.chain >= 2:
            self.split = 0.5  # double-click the divider: halves again
            self._rebuild()
            return
        if self.mode != "diff" or event.x >= self._content_w() or event.y >= self._view_h():
            return
        if event.y == 0 and self._sticky():
            return
        v = int(self.scroll_offset.y) + event.y
        if v < len(self.vlines) and self.items[self.vlines[v][0]][0] == "fold":
            self.open_fold(self.vlines[v][0])

    def _wheel_side(self, event: events.MouseEvent) -> bool:
        div = self._divider_x()
        return div is not None and event.x < div

    def on_mouse_scroll_down(self, event: events.MouseScrollDown) -> None:
        if event.shift or event.ctrl:
            self.pan_side(self._wheel_side(event), WHEEL_PAN)
            event.stop()

    def on_mouse_scroll_up(self, event: events.MouseScrollUp) -> None:
        if event.shift or event.ctrl:
            self.pan_side(self._wheel_side(event), -WHEEL_PAN)
            event.stop()

    def on_mouse_scroll_right(self, event: events.MouseScrollRight) -> None:
        self.pan_side(self._wheel_side(event), WHEEL_PAN)
        event.stop()

    def on_mouse_scroll_left(self, event: events.MouseScrollLeft) -> None:
        self.pan_side(self._wheel_side(event), -WHEEL_PAN)
        event.stop()

    # ---- drawing ----------------------------------------------------------
    def _strip(self, text: Text, width: int) -> Strip:
        text.truncate(width, pad=True)
        base = Style(bgcolor=theme.GROUND, color=theme.FG)
        return Strip(list(text.render(self.app.console))).apply_style(base).crop_extend(0, width, base)

    def render_line(self, y: int) -> Strip:
        width = self.scrollable_content_region.width
        cw = max(0, width - RULER)
        line = self._content(y, cw)
        line.truncate(cw, pad=True)
        if self.hit is not None and int(self.scroll_offset.y) + y == self.hit and y < self._view_h():
            line.stylize(Style(reverse=True))
        return self._strip(line + self._ruler_cells(y), width)

    def _content(self, y: int, width: int) -> Text:
        gray = Style(color=theme.GRAY)
        if self.mode == "empty":
            return Text(" " + self.empty_text if y == 0 else "", style=gray)
        if self.mode == "text":
            row = int(self.scroll_offset.y) + y
            if row >= len(self.text_lines):
                return Text("")
            line = self.text_lines[row]
            style = Style(color=theme.YELLOW) if row == 0 and line.startswith("commit ") else Style()
            return Text(" ") + self._cut(Text(line, style=style), self.x_new, width - 1)
        if self._hbar and y == self.scrollable_content_region.height - 1:
            return self._hbar_line(width)
        if y == 0:
            sticky = self._sticky()
            if sticky:
                t = Text(" " + sticky, style=Style(bold=True, bgcolor=theme.SELECTION_IDLE))
                t.truncate(width, overflow="ellipsis", pad=True)
                return t
        v = int(self.scroll_offset.y) + y
        if v >= len(self.vlines):
            return Text("")
        idx, part = self.vlines[v]
        it = self.items[idx]
        if it[0] == "note":
            return Text(" " + (self.note or ""), style=Style(color=theme.YELLOW))
        if it[0] == "fold":
            n = it[2] - it[1]
            t = Text(f"  ⋯ {n} unchanged line{'s' if n != 1 else ''}", style=Style(color=theme.GRAY, bgcolor=theme.SELECTION_IDLE))
            t.truncate(width, pad=True)
            return t
        r = self.rows[it[1]]
        if self.layout_mode == "side":
            return self._side_line(r, width, part)
        return self._inline_line(r, width, part)

    def _sticky(self) -> str:
        """The scopes the top line of a diff sits in (VS Code's sticky scroll), or ""."""
        top = int(self.scroll_offset.y)
        if self.mode != "diff" or top == 0 or top >= len(self.vlines):
            return ""
        it = self.items[self.vlines[top][0]]
        if it[0] == "fold":
            k = it[1]
        elif it[0] == "row":
            k = it[1]
        else:
            return ""
        r = self.rows[k]
        lines, no = (self._prep.new, r.new_no) if r.new_no else (self._prep.old, r.old_no)
        if not no:
            return ""
        chain = scope_chain(lines, no - 1, self._path.lower().endswith((".md", ".markdown")))
        return " › ".join(chain)

    def _cut(self, t: Text, x: int, width: int) -> Text:
        """`t` panned by `x` characters, cropped and padded to `width` screen cells
        (wide characters such as CJK take two cells)."""
        t = t[x:] if x < len(t) else Text("", style=t.style)
        t.truncate(max(0, width), pad=True)
        return t

    def _styled(self, text: str, no: int | None, hl: list[Text] | None, spans: tuple[tuple[int, int], ...], bg: str | None, old: bool) -> Text:
        base = Style(bgcolor=bg) if bg else Style()
        src = hl[no - 1] if hl and no and no - 1 < len(hl) and hl[no - 1].plain == text else None
        t = Text(text, style=base, spans=list(src.spans) if src else None)
        if bg:
            for a, b in spans:
                t.stylize(Style(bgcolor=WORD_BG[old]), a, b)
        return t

    def _piece(self, t: Text, width: int, x: int, part: int) -> Text:
        if not self.wrap:
            return self._cut(t, x, width)
        starts = breaks(t.plain, width)
        if part >= len(starts):
            return self._cut(Text("", style=t.style), 0, width)
        end = starts[part + 1] if part + 1 < len(starts) else len(t)
        return self._cut(t[starts[part]:end], 0, width)

    def _half(self, r: Row, width: int, old: bool, part: int = 0) -> Text:
        no, text, spans = (r.old_no, r.old, r.old_spans) if old else (r.new_no, r.new, r.new_spans)
        tw = max(0, width - NUM)
        if no is None:
            return Text(" " * NUM, style=Style(color=theme.GRAY)) + Text(HATCH * tw, style=Style(color=DIVIDER))
        bg = LINE_BG[old] if r.kind == "changed" or r.kind == ("removed" if old else "added") else None
        num = Text(f"{no:>4} " if part == 0 else " " * NUM, style=Style(color=theme.GRAY, bgcolor=bg))
        styled = self._styled(text or "", no, self._prep.old_hl if old else self._prep.new_hl, spans, bg, old)
        return num + self._piece(styled, tw, self.x_old if old else self.x_new, part)

    def _side_line(self, r: Row, width: int, part: int = 0) -> Text:
        left_w, right_w = self._halves(width)
        lit = self._drag == "split" or self._hover_div
        return (
            self._half(r, left_w, True, part)
            + Text("│", style=Style(color=theme.BLUE if lit else DIVIDER))
            + self._half(r, right_w, False, part)
        )

    def _inline_line(self, r: Row, width: int, part: int = 0) -> Text:
        removed = r.kind == "removed"
        bg = {"removed": theme.REMOVED_BG, "added": theme.ADDED_BG}.get(r.kind)
        sign = {"removed": "-", "added": "+"}.get(r.kind, " ") if part == 0 else " "
        o = f"{r.old_no:>4}" if r.old_no and part == 0 else "    "
        n = f"{r.new_no:>4}" if r.new_no and part == 0 else "    "
        no, text, spans = (r.old_no, r.old, r.old_spans) if removed else (r.new_no, r.new, r.new_spans)
        tw = max(0, width - INLINE_GUTTER)
        nums = Text(f"{o} {n} ", style=Style(color=theme.GRAY, bgcolor=bg))
        sign_t = Text(sign, style=Style(color=theme.RED if sign == "-" else theme.GREEN, bgcolor=bg))
        styled = self._styled(text or "", no, self._prep.old_hl if removed else self._prep.new_hl, spans, bg, removed)
        return nums + sign_t + Text(" ", style=Style(bgcolor=bg)) + self._piece(styled, tw, self.x_new, part)

    def _hbar_line(self, width: int) -> Text:
        line = Text(" " * width)
        for old, start, tw in self._bar_spans():
            widest = self._widest(old)
            if widest <= tw or tw <= 0:
                continue
            thumb = max(1, tw * tw // widest)
            x = self.x_old if old else self.x_new
            pos = round(x * (tw - thumb) / (widest - tw))
            line.stylize(Style(bgcolor=THUMB), start + pos, start + pos + thumb)
        return line

    def _ruler_cells(self, y: int) -> Text:
        h = max(1, self.scrollable_content_region.height)
        total = self._height()
        top = int(self.scroll_offset.y)
        view_h = self._view_h()
        thumb = total > view_h and top * h // total <= y < max(top * h // total + 1, math.ceil((top + view_h) * h / total))
        bg = THUMB if thumb else theme.GROUND
        red, green = self._ruler_marks(h)
        left = Text("▐", style=Style(color=theme.RED, bgcolor=bg)) if red[y] else Text(" ", style=Style(bgcolor=bg))
        right = Text("▌", style=Style(color=theme.GREEN, bgcolor=bg)) if green[y] else Text(" ", style=Style(bgcolor=bg))
        return left + right

    def _ruler_marks(self, h: int) -> tuple[list[bool], list[bool]]:
        """Which screen rows of the change map show removed (red) and added (green) lines."""
        key = (h, self._version, self.mode, self.layout_mode)
        if key == self._ruler_key and len(self._ruler[0]) == h:
            return self._ruler
        red, green = [False] * h, [False] * h
        total = len(self.vlines)
        if self.mode == "diff" and total:
            rows = self.rows
            for v, (idx, _) in enumerate(self.vlines):
                it = self.items[idx]
                if it[0] != "row":
                    continue
                kind = rows[it[1]].kind
                if kind == "same":
                    continue
                y = min(h - 1, v * h // total) if total > h else v
                if y >= h:
                    continue
                if kind in ("removed", "changed"):
                    red[y] = True
                if kind in ("added", "changed"):
                    green[y] = True
        self._ruler_key, self._ruler = key, (red, green)
        return self._ruler
