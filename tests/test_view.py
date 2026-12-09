"""[4] View features in the style of VS Code's diff editor."""

from __future__ import annotations

from types import SimpleNamespace

from conftest import commit, write
from test_app import SIZE, settle

from gitpane import theme
from gitpane.app import GitpaneApp
from gitpane.diff import Row, word_spans
from gitpane.widgets.view import DiffView, breaks, scope_chain


def _bgs(strip) -> set[str]:
    return {seg.style.bgcolor.name for seg in strip if seg.style and seg.style.bgcolor}


def _text(view: DiffView, y: int) -> str:
    return "".join(seg.text for seg in view.render_line(y))


def test_word_spans_mark_only_the_changed_word():
    assert word_spans("total = price * 2", "total = cost * 2") == (((8, 13),), ((8, 12),))
    assert word_spans("same", "same") == ((), ())


def test_breaks_by_cells():
    assert breaks("abcdef", 4) == [0, 4]
    assert breaks("中文中文", 4) == [0, 2]  # two wide characters fill four cells
    assert breaks("", 4) == [0]


def test_scope_chain_code_and_markdown():
    code = ["class A:", "    def f(self):", "        x = 1", "", "        y = 2"]
    assert scope_chain(code, 4) == ["class A:", "def f(self):"]
    md = ["# Title", "text", "## Part", "more", "### Sub", "line"]
    assert scope_chain(md, 5, markdown=True) == ["# Title", "## Part", "### Sub"]


async def test_word_level_and_syntax_colours(make_repo):
    repo = make_repo("w")
    commit(repo, {"m.py": "def f():\n    return price\n"})
    write(repo, {"m.py": "def f():\n    return cost\n"})
    app = GitpaneApp([repo])
    async with app.run_test(size=SIZE) as pilot:
        await settle(pilot, app)
        view = app.view
        line = view.render_line(1)
        bgs = _bgs(line)
        assert theme.REMOVED_WORD_BG.lower() in bgs and theme.ADDED_WORD_BG.lower() in bgs
        first = view.render_line(0)
        assert any(seg.text == "def" and seg.style.color and seg.style.color.name == theme.MAGENTA.lower() for seg in first)


async def test_fold_opens_on_click_and_enter(make_repo):
    repo = make_repo("fold")
    lines = [f"l{i}" for i in range(40)]
    commit(repo, {"f.txt": "\n".join(lines) + "\n"})
    lines[20] = "changed"
    write(repo, {"f.txt": "\n".join(lines) + "\n"})
    app = GitpaneApp([repo])
    async with app.run_test(size=SIZE) as pilot:
        await settle(pilot, app)
        view = app.view
        await pilot.press("4", "g")
        assert [it for it in view.items if it[0] == "fold"] == [("fold", 0, 17), ("fold", 24, 40)]
        assert "17 unchanged lines" in _text(view, 0)
        await pilot.click(view, offset=(5, 0))
        assert [it for it in view.items if it[0] == "fold"] == [("fold", 24, 40)]
        await pilot.press("G", "enter")
        assert not any(it[0] == "fold" for it in view.items)


async def test_wrap_and_line_range(make_repo):
    repo = make_repo("wrap")
    commit(repo, {"f.txt": "a\n"})
    write(repo, {"f.txt": "a\n" + "word " * 100 + "\n"})
    app = GitpaneApp([repo])
    async with app.run_test(size=SIZE) as pilot:
        await settle(pilot, app)
        view = app.view
        assert len(view.vlines) == 2 and view._hbar  # one long line, scrolls sideways
        await pilot.press("4", "w")
        assert len(view.vlines) > 3 and not view._hbar
        assert "Lines 1–2 of 2" in app.keys_text


async def test_ignore_whitespace(make_repo):
    repo = make_repo("ws")
    commit(repo, {"f.txt": "a\nb\n"})
    write(repo, {"f.txt": "a  \nb\n"})
    app = GitpaneApp([repo])
    async with app.run_test(size=SIZE) as pilot:
        await settle(pilot, app)
        view = app.view
        assert [r.kind for r in view.rows] == ["changed", "same"]
        await pilot.press("4", "i")
        for w in list(app.workers):
            if w.group == "view-prep":
                await w.wait()
        await pilot.pause()
        assert [r.kind for r in view.rows] == ["same", "same"]
        # The option holds for the next file too.
        assert app.view.ignore_ws


async def test_sticky_header(make_repo):
    repo = make_repo("sticky")
    body = "".join(f"        x{i} = {i}\n" for i in range(80))
    commit(repo, {"m.py": "class A:\n    def run(self):\n" + body})
    write(repo, {"m.py": "class A:\n    def run(self):\n" + body.replace("x70 = 70", "x70 = 0")})
    app = GitpaneApp([repo])
    async with app.run_test(size=SIZE) as pilot:
        await settle(pilot, app)
        view = app.view
        await pilot.press("4", "z", "g")
        assert "class A:" in _text(view, 0) and "›" not in _text(view, 0)  # at the top: the file itself
        for _ in range(30):
            await pilot.press("j")
        assert "class A: › def run(self):" in _text(view, 0)


async def test_change_map_and_click_scrolls(make_repo):
    repo = make_repo("ruler")
    lines = [f"l{i}" for i in range(300)]
    commit(repo, {"f.txt": "\n".join(lines) + "\n"})
    lines[290] = "changed"
    write(repo, {"f.txt": "\n".join(lines) + "\n"})
    app = GitpaneApp([repo])
    async with app.run_test(size=SIZE) as pilot:
        await settle(pilot, app)
        view = app.view
        await pilot.press("4", "z", "g")
        h = view.scrollable_content_region.height
        red, green = view._ruler_marks(h)
        assert red == green and sum(red) == 1 and red.index(True) > h * 0.8  # near the bottom, red and green
        width = view.scrollable_content_region.width
        await pilot.click(view, offset=(width - 1, h - 1))
        assert int(view.scroll_offset.y) == int(view.max_scroll_y)


async def test_drag_divider_and_pan_each_side(make_repo):
    repo = make_repo("split")
    commit(repo, {"f.txt": "short\n" + "old " * 60 + "\n"})
    write(repo, {"f.txt": "short\n" + "new " * 60 + "\n"})
    app = GitpaneApp([repo])
    async with app.run_test(size=SIZE) as pilot:
        await settle(pilot, app)
        view = app.view
        div = view._divider_x()
        await pilot.mouse_down(view, offset=(div, 3))
        await pilot.hover(view, offset=(div - 10, 3))
        await pilot.mouse_up(view, offset=(div - 10, 3))
        assert view._divider_x() < div and view.split < 0.5
        await pilot.click(view, offset=(view._divider_x(), 3), times=2)
        assert view.split == 0.5
        # Shift + wheel over one side scrolls only that side.
        view.on_mouse_scroll_down(SimpleNamespace(shift=True, ctrl=False, x=2, stop=lambda: None))
        assert view.x_old > 0 and view.x_new == 0
        view.on_mouse_scroll_down(SimpleNamespace(shift=True, ctrl=False, x=div + 5, stop=lambda: None))
        assert view.x_new > 0
        # Dragging the right side's scrollbar to its end shows the end of the new line.
        h = view.scrollable_content_region.height
        await pilot.click(view, offset=(view._content_w() - 1, h - 1))
        assert view.x_new == view._clamp_x(10**6, False) > 0
        # The arrows pan both and stop at the longest line's end.
        await pilot.press("4", *["right"] * 100)
        assert view.x_old == view._clamp_x(10**6, True)


def test_wide_characters_keep_columns_when_wrapped():
    view = DiffView()
    view.layout_mode = "side"
    view.wrap = True
    row = Row("changed", 1, "中文" * 40, 1, "abc")
    assert view._side_line(row, 60, 1).cell_len == 60
