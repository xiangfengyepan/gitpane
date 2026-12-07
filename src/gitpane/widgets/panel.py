"""A bordered panel whose title can hold clickable tabs: `[n]─Tab ─ Tab ─ extra`."""

from __future__ import annotations

from textual import events
from textual.containers import Vertical
from textual.content import Content
from textual.message import Message

from .. import theme

TITLE_X = 3  # "╭─ " before the title text


class Panel(Vertical):
    class TabClicked(Message):
        def __init__(self, panel: "Panel", tab: str) -> None:
            super().__init__()
            self.panel = panel
            self.tab = tab

    def __init__(self, number: int, **kw) -> None:
        super().__init__(classes="panel", **kw)
        self.number = number
        self._spans: list[tuple[int, int, str]] = []
        self.plain_title = ""
        self._title_args: tuple[list[str], str | None, str] = ([], None, "")
        self._drag: str | None = None  # the border being dragged, see GitpaneApp.edge_at
        self._dragged = False

    def set_title(self, tabs: list[str], current: str | None = None, extra: str = "") -> None:
        self._title_args = (tabs, current, extra)
        focused = self.has_focus_within
        parts: list[tuple[str, str] | str] = [(f"[{self.number}]─", theme.GRAY)]
        pos = len(parts[0][0])
        self._spans = []
        for i, tab in enumerate(tabs):
            if i:
                parts.append((" ─ ", theme.GRAY))
                pos += 3
            if tab == current:
                style = f"bold {theme.GREEN if focused else theme.FG}"
            else:
                style = theme.GRAY if len(tabs) > 1 else f"bold {theme.FG}"
            parts.append((tab, style))
            self._spans.append((pos, pos + len(tab), tab))
            pos += len(tab)
        if extra:
            parts.append((f" ─ {extra}", theme.GRAY))
        self.plain_title = "".join(p if isinstance(p, str) else p[0] for p in parts)
        self.border_title = Content.assemble(*parts)

    def on_descendant_focus(self) -> None:
        self.set_title(*self._title_args)

    def on_descendant_blur(self) -> None:
        self.call_after_refresh(lambda: self.set_title(*self._title_args))

    # ---- resizing by dragging a border -----------------------------------------
    def on_mouse_down(self, event: events.MouseDown) -> None:
        edge = self.app.edge_at(self, event.x, event.y)  # type: ignore[attr-defined]
        if edge is None or event.button != 1:
            return
        self._drag = edge
        self.capture_mouse()
        self.app.resize_begin(edge)  # type: ignore[attr-defined]
        event.stop()

    def on_mouse_move(self, event: events.MouseMove) -> None:
        if self._drag:
            self.app.resize_to(self._drag, event.screen_x, event.screen_y)  # type: ignore[attr-defined]
        else:
            self.app.hover_edge(self.app.edge_at(self, event.x, event.y))  # type: ignore[attr-defined]

    def on_mouse_up(self, event: events.MouseUp) -> None:
        if self._drag:
            self.release_mouse()
            self._drag = None
            self._dragged = True
            self.app.resize_end()  # type: ignore[attr-defined]
            event.stop()

    def on_leave(self, event: events.Leave) -> None:
        if not self._drag:
            self.app.hover_edge(None)  # type: ignore[attr-defined]

    def on_click(self, event: events.Click) -> None:
        if self._dragged:  # the click that ends a drag is not a tab click
            self._dragged = False
            if event.chain >= 2 and self.app.edge_at(self, event.x, event.y):  # type: ignore[attr-defined]
                self.app.reset_sizes()  # type: ignore[attr-defined]
            return
        if event.y != 0:
            return
        x = event.x - TITLE_X
        for start, end, tab in self._spans:
            if start <= x < end:
                self.post_message(self.TabClicked(self, tab))
                event.stop()
                return
