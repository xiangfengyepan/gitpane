"""Pilot tests for the four panels (headless; prompting git runs via the no-suspend fallback)."""

from __future__ import annotations

from pathlib import Path

import pytest
from conftest import commit, init, sh, write

from gitpane.app import GitpaneApp
from gitpane.reads import read_branches, read_status
from gitpane.widgets.dialogs import ConfirmDialog, InputDialog

SIZE = (150, 40)


async def settle(pilot, app, flows: bool = False) -> None:
    groups = ("reload", "view", "flow") if flows else ("reload", "view")
    for _ in range(6):
        await pilot.pause()
        for w in list(app.workers):
            if w.group in groups and not w.is_finished:
                await w.wait()
    await pilot.pause()


def titles(app) -> dict[str, str]:
    return {pid: app.query_one(f"#{pid}").plain_title for pid in ("repo", "changes", "graph", "view")}


def ids(app, name: str) -> list[str]:
    return [it.id for it in app.rows(name).items]


@pytest.fixture
def repos(tmp_path: Path) -> tuple[Path, Path]:
    a = init(tmp_path / "alpha")
    commit(a, {"README.md": "# a\n", "src/app.py": "1\n2\n3\n"}, "initial")
    sh(a, "switch", "-q", "-c", "feature")
    commit(a, {"src/feat.py": "f\n"}, "add feature")
    sh(a, "switch", "-q", "main")
    commit(a, {"README.md": "# a\nmore\n"}, "readme")
    sh(a, "tag", "v1")
    write(a, {"src/app.py": "1\nTWO\n3\n", "new.txt": "n\n"})
    b = init(tmp_path / "beta")
    commit(b, {"b.txt": "b\n"}, "beta start")
    return a, b


async def test_panels_titles_and_focus(repos):
    app = GitpaneApp(list(repos))
    async with app.run_test(size=SIZE) as pilot:
        await settle(pilot, app)
        t = titles(app)
        assert t["repo"] == "[1]─Status ─ Branches ─ Stash"
        assert t["changes"].startswith("[2]─Changes")
        assert t["graph"] == "[3]─Graph ─ list"
        assert t["view"].startswith("[4]─Side by side ─ Inline")
        await pilot.press("3")
        assert app.focused.id == "graph-list"
        assert "Expand: enter | Checkout: s | Revert: r | Copy hash: c" in app.keys_text
        await pilot.press("1")
        assert "Sync: Y" in app.keys_text


async def test_status_selects_repo(repos):
    a, b = repos
    app = GitpaneApp([a, b])
    async with app.run_test(size=SIZE) as pilot:
        await settle(pilot, app)
        await pilot.press("1", "down")
        await settle(pilot, app)
        assert app.active == b
        assert ids(app, "changes") == []
        assert any("beta start" in str(it.left) for it in app.rows("graph").items)


async def test_tabs_arrows_and_click(repos):
    app = GitpaneApp(list(repos))
    async with app.run_test(size=SIZE) as pilot:
        await settle(pilot, app)
        await pilot.press("1", "right")
        assert app.tab == "Branches"
        await pilot.press("right")
        assert app.tab == "Stash"
        await pilot.press("right")
        assert app.tab == "Status"
        # "[1]─Status ─ Branches" : Branches starts at title column 13, title starts 3 columns in
        await pilot.click("#repo", offset=(3 + 14, 0))
        assert app.tab == "Branches"


async def test_changes_groups_and_view(repos):
    app = GitpaneApp(list(repos))
    async with app.run_test(size=SIZE) as pilot:
        await settle(pilot, app)
        assert ids(app, "changes") == ["hdr:U", "U:new.txt", "U:src/app.py"]
        assert app.rows("changes").current.id == "U:new.txt"
        await pilot.press("down")
        await settle(pilot, app)
        view = app.view
        assert view.mode == "diff" and view.title == "src/app.py"
        assert [r.kind for r in view.rows] == ["same", "changed", "same"]
        assert "src/app.py" in titles(app)["view"]


async def test_stage_unstage_file_and_group(repos):
    a, _ = repos
    app = GitpaneApp(list(repos))
    async with app.run_test(size=SIZE) as pilot:
        await settle(pilot, app)
        await pilot.press("down", "space")
        await settle(pilot, app, flows=True)
        assert ids(app, "changes") == ["hdr:S", "S:src/app.py", "hdr:U", "U:new.txt"]
        app.rows("changes").select(0)
        await pilot.press("space")
        await settle(pilot, app, flows=True)
        assert ids(app, "changes") == ["hdr:U", "U:new.txt", "U:src/app.py"]
        app.rows("changes").select(0)
        await pilot.press("space")
        await settle(pilot, app, flows=True)
        assert all(c.staged for c in read_status(a).changes)


async def test_commit_refused_then_committed(repos):
    a, _ = repos
    app = GitpaneApp(list(repos))
    async with app.run_test(size=SIZE) as pilot:
        await settle(pilot, app)
        await pilot.press("c")
        assert "Nothing staged" in app.message_text
        sh(a, "add", "new.txt")
        app.reload()
        await settle(pilot, app)
        await pilot.press("c")
        await pilot.pause()
        assert isinstance(app.screen, InputDialog)
        await pilot.press("enter")  # empty: refused, stays open
        await pilot.pause()
        assert isinstance(app.screen, InputDialog)
        await pilot.press(*"add new", "enter")
        await settle(pilot, app, flows=True)
        assert "add new" in sh(a, "log", "-1", "--format=%s")


async def test_discard_confirm_cancel_and_ok(repos):
    a, _ = repos
    app = GitpaneApp(list(repos))
    async with app.run_test(size=SIZE) as pilot:
        await settle(pilot, app)
        await pilot.press("down", "d")
        await pilot.pause()
        assert isinstance(app.screen, ConfirmDialog)
        await pilot.press("escape")
        await settle(pilot, app, flows=True)
        assert (a / "src/app.py").read_text() == "1\nTWO\n3\n"
        await pilot.press("d")
        await pilot.pause()
        await pilot.press("enter")
        await settle(pilot, app, flows=True)
        assert (a / "src/app.py").read_text() == "1\n2\n3\n"


async def test_discard_all(repos):
    a, _ = repos
    app = GitpaneApp(list(repos))
    async with app.run_test(size=SIZE) as pilot:
        await settle(pilot, app)
        await pilot.press("D")
        await pilot.pause()
        assert isinstance(app.screen, ConfirmDialog)
        await pilot.press("enter")
        await settle(pilot, app, flows=True)
        assert read_status(a).changes == [] and not (a / "new.txt").exists()
        assert "No changes in alpha" in app.rows("changes").empty


async def test_stash_then_stash_tab_and_pop(repos):
    a, _ = repos
    app = GitpaneApp(list(repos))
    async with app.run_test(size=SIZE) as pilot:
        await settle(pilot, app)
        await pilot.press("s")
        await pilot.pause()
        await pilot.press("enter")
        await settle(pilot, app, flows=True)
        assert read_status(a).changes == []
        await pilot.press("1", "left")
        await settle(pilot, app)
        assert app.tab == "Stash"
        assert ids(app, "changes")[0] == "hdr:stash"
        assert {i.split(":")[-1] for i in ids(app, "changes")[1:]} == {"new.txt", "src/app.py"}
        assert "Pop: p | Drop: d" == app.keys_text
        assert "stash@{0}" in titles(app)["changes"]
        await pilot.press("p")
        await pilot.pause()
        await pilot.press("escape")
        await settle(pilot, app, flows=True)
        assert read_status(a).changes == []
        await pilot.press("p")
        await pilot.pause()
        await pilot.press("enter")
        await settle(pilot, app, flows=True)
        assert len(read_status(a).changes) == 2


async def test_branch_switch_and_delete(repos):
    a, _ = repos
    app = GitpaneApp(list(repos))
    async with app.run_test(size=SIZE) as pilot:
        await settle(pilot, app)
        await pilot.press("1", "right")
        await settle(pilot, app)
        assert ids(app, "repo") == ["b:False:feature", "b:False:main"]
        app.rows("repo").select(0)
        await pilot.press("enter")
        await settle(pilot, app, flows=True)
        assert read_status(a).branch == "feature"
        app.rows("repo").select(1)
        await pilot.press("d")
        await pilot.pause()
        await pilot.press("escape")
        await settle(pilot, app, flows=True)
        assert "main" in [b.name for b in read_branches(a)]
        app.rows("repo").select(0)  # current branch: refused, no dialog
        await pilot.press("d")
        await pilot.pause()
        assert not isinstance(app.screen, ConfirmDialog)
        assert "switch to another branch first" in app.message_text


async def test_new_branch(repos):
    a, _ = repos
    app = GitpaneApp(list(repos))
    async with app.run_test(size=SIZE) as pilot:
        await settle(pilot, app)
        await pilot.press("1", "right", "n")
        await pilot.pause()
        await pilot.press(*"topic", "enter")
        await settle(pilot, app, flows=True)
        assert read_status(a).branch == "topic"


async def test_git_refusal_shown(repos):
    a, _ = repos
    sh(a, "switch", "-q", "feature")
    write(a, {"src/feat.py": "local edit\n"})
    app = GitpaneApp(list(repos))
    async with app.run_test(size=SIZE) as pilot:
        await settle(pilot, app)
        await pilot.press("1", "right")
        await settle(pilot, app)
        app.rows("repo").select(ids(app, "repo").index("b:False:main"))
        await pilot.press("enter")
        await settle(pilot, app, flows=True)
        msg = app.query_one("#message")
        assert msg.has_class("error")
        assert read_status(a).branch == "feature"


async def test_graph_badges_expand_tree_copy(repos):
    a, _ = repos
    app = GitpaneApp(list(repos))
    async with app.run_test(size=SIZE) as pilot:
        await settle(pilot, app)
        await pilot.press("3")
        await settle(pilot, app)
        rows = [str(it.left) for it in app.rows("graph").items]
        assert any("[HEAD → main]" in r and "[v1]" in r for r in rows)
        assert any("[feature]" in r for r in rows)
        assert app.view.mode == "text" and app.view.text_lines[0].startswith("commit ")
        assert rows[0].index("[HEAD → main]") < rows[0].index("readme")
        await pilot.press("enter")
        await settle(pilot, app)
        assert any(i.startswith("f:") and i.endswith("README.md") for i in ids(app, "graph"))
        assert any("▾" in str(it.left) for it in app.rows("graph").items[:1])
        app.rows("graph").select(1)
        await settle(pilot, app)
        assert app.view.mode == "diff"
        await pilot.press("c")
        assert app.clipboard == app.commits[0].hash
        await pilot.press("t")
        assert titles(app)["graph"] == "[3]─Graph ─ tree"


async def test_graph_tree_dirs(repos):
    a, _ = repos
    app = GitpaneApp(list(repos))
    async with app.run_test(size=SIZE) as pilot:
        await settle(pilot, app)
        await pilot.press("3")
        hashes = [c.hash for c in app.commits]
        feature = next(c for c in app.commits if c.subject == "add feature")
        app.rows("graph").select(hashes.index(feature.hash))
        await pilot.press("enter", "t")
        await settle(pilot, app)
        got = [i for i in ids(app, "graph") if i.startswith(("d:", "f:"))]
        assert got == [f"d:{feature.hash}:src", f"f:{feature.hash}:src/feat.py"]


async def test_checkout_commit_detaches(repos):
    a, _ = repos
    sh(a, "stash", "push", "-q", "-u")
    app = GitpaneApp(list(repos))
    async with app.run_test(size=SIZE) as pilot:
        await settle(pilot, app)
        await pilot.press("3", "down", "s")
        await pilot.pause()
        assert isinstance(app.screen, ConfirmDialog)
        await pilot.press("enter")
        await settle(pilot, app, flows=True)
        st = read_status(a)
        assert st.detached
        labels = [str(it.left) for it in app.rows("repo").items]
        assert any("(detached)" in l for l in labels)


async def test_revert(repos):
    a, _ = repos
    sh(a, "stash", "push", "-q", "-u")
    app = GitpaneApp(list(repos))
    async with app.run_test(size=SIZE) as pilot:
        await settle(pilot, app)
        await pilot.press("3", "r")
        await pilot.pause()
        await pilot.press("enter")
        await settle(pilot, app, flows=True)
        assert sh(a, "log", "-1", "--format=%s").startswith('Revert "readme"')


async def test_load_more(make_repo):
    repo = make_repo("many")
    for i in range(230):
        sh(repo, "commit", "-q", "--allow-empty", "-m", f"c{i}")
    app = GitpaneApp([repo])
    async with app.run_test(size=SIZE) as pilot:
        await settle(pilot, app)
        assert len(app.commits) == 200
        await pilot.press("3", "end")
        await settle(pilot, app)
        assert len(app.commits) == 230


async def test_view_layout_and_next_change(make_repo):
    repo = make_repo("long")
    lines = [f"line {i}" for i in range(200)]
    commit(repo, {"f.txt": "\n".join(lines) + "\n"})
    lines[10] = "changed 10"
    lines[150] = "changed 150"
    write(repo, {"f.txt": "\n".join(lines) + "\n"})
    app = GitpaneApp([repo])
    async with app.run_test(size=SIZE) as pilot:
        await settle(pilot, app)
        view = app.view
        assert view.layout_mode == "side"
        assert int(view.scroll_offset.y) == 8  # first change, 2 lines of context
        await pilot.press("4", "right_square_bracket")
        assert int(view.scroll_offset.y) == 148
        await pilot.press("left_square_bracket")
        assert int(view.scroll_offset.y) == 8
        await pilot.press("v")
        assert view.layout_mode == "inline" and "removed" in [r.kind for r in view.rows]
        assert "Inline" in titles(app)["view"]
        await pilot.press("escape")
        assert app.focused.id == "changes-list"


async def test_binary_note(make_repo):
    repo = make_repo("bin")
    commit(repo, {"a": "1\n"})
    (repo / "img.bin").write_bytes(b"\x00\x01")
    app = GitpaneApp([repo])
    async with app.run_test(size=SIZE) as pilot:
        await settle(pilot, app)
        assert app.view.note == "Binary file — not shown"


async def test_unborn_repo(make_repo):
    repo = make_repo("fresh")
    write(repo, {"a.txt": "1\n"})
    app = GitpaneApp([repo])
    async with app.run_test(size=SIZE) as pilot:
        await settle(pilot, app)
        assert app.commits == []
        assert "No commits yet." == app.rows("graph").empty
        assert any("(no commits)" in str(it.left) for it in app.rows("repo").items)
        await pilot.press("space")
        await settle(pilot, app, flows=True)
        assert read_status(repo).changes[0].staged == "A"


async def test_quit_q_not_in_dialog(repos):
    app = GitpaneApp(list(repos))
    async with app.run_test(size=SIZE) as pilot:
        await settle(pilot, app)
        await pilot.press("D")
        await pilot.pause()
        await pilot.press("q")
        await pilot.pause()
        assert app.is_running and isinstance(app.screen, ConfirmDialog)
        await pilot.press("escape")
        await pilot.pause()
        await pilot.press("q")
        await pilot.pause()
    assert not app.is_running


async def test_commit_message_wraps(make_repo):
    repo = make_repo("wrap")
    sh(repo, "commit", "-q", "--allow-empty", "-m", "subject", "-m", "word " * 80)
    app = GitpaneApp([repo])
    async with app.run_test(size=SIZE) as pilot:
        await settle(pilot, app)
        await pilot.press("3")
        await settle(pilot, app)
        width = app.view.scrollable_content_region.width
        assert app.view.mode == "text"
        assert all(len(line) <= width - 2 for line in app.view.text_lines)
        assert sum("word" in line for line in app.view.text_lines) > 1


async def test_switch_repo_drops_old_lists_at_once(repos):
    a, b = repos
    app = GitpaneApp([a, b])
    async with app.run_test(size=SIZE) as pilot:
        await settle(pilot, app)
        assert app.branches and app.commits
        app.switch_repo(b)
        assert app.branches == [] and app.stashes == [] and app.commits == []
        assert ids(app, "graph") == []
        await settle(pilot, app)
        assert [x.name for x in app.branches] == ["main"]


async def test_old_diff_does_not_replace_newer_view(repos):
    app = GitpaneApp(list(repos))
    async with app.run_test(size=SIZE) as pilot:
        await settle(pilot, app)
        await pilot.press("down", "1")
        await settle(pilot, app)
        assert app.view.mode == "empty"


async def test_click_commit_expands_and_wheel_loads_more(make_repo):
    repo = make_repo("many")
    for i in range(230):
        sh(repo, "commit", "-q", "--allow-empty", "-m", f"c{i}")
    app = GitpaneApp([repo])
    async with app.run_test(size=SIZE) as pilot:
        await settle(pilot, app)
        await pilot.click("#graph-list", offset=(5, 0))
        await settle(pilot, app)
        assert app.commits[0].hash in app.expanded
        app.rows("graph").scroll_end(animate=False, immediate=True)
        await settle(pilot, app)
        assert len(app.commits) == 230


async def test_view_line_range_in_keys(make_repo):
    repo = make_repo("range")
    commit(repo, {"f.txt": "".join(f"{i}\n" for i in range(100))})
    write(repo, {"f.txt": "".join(f"{i}\n" for i in range(101))})
    app = GitpaneApp([repo])
    async with app.run_test(size=SIZE) as pilot:
        await settle(pilot, app)
        await pilot.press("4")
        await settle(pilot, app)
        assert "Lines " in app.keys_text and "of 101" in app.keys_text


def test_wide_characters_keep_columns():
    from gitpane.diff import Row
    from gitpane.widgets.view import DiffView

    view = DiffView()
    view.layout_mode = "side"
    row = Row("changed", 1, "中文" * 40, 1, "abc")
    assert view._side_line(row, 60).cell_len == 60
    assert view._inline_line(Row("added", None, None, 1, "中文" * 40), 60).cell_len == 60


async def test_drag_borders_to_resize(repos):
    app = GitpaneApp(list(repos))
    async with app.run_test(size=SIZE) as pilot:
        await settle(pilot, app)
        left = app.query_one("#left")
        repo, changes, graph = (app.query_one(f"#{p}") for p in ("repo", "changes", "graph"))
        # vertical border: the right border column of [1]
        right_x = repo.outer_size.width - 1
        await pilot.mouse_down("#repo", offset=(right_x, 3))
        await pilot.hover("#repo", offset=(right_x + 20, 3))
        await pilot.mouse_up("#repo", offset=(right_x + 20, 3))
        await pilot.pause()
        assert left.outer_size.width == right_x + 21
        # [1]/[2] border: [2]'s bottom stays where it was
        bottom2 = changes.region.y + changes.outer_size.height
        h = repo.outer_size.height  # offsets are relative to [1], which grows while dragging
        await pilot.mouse_down("#repo", offset=(5, h - 1))
        await pilot.hover("#repo", offset=(5, h + 3))
        await pilot.mouse_up("#repo", offset=(5, h + 3))
        await pilot.pause()
        assert repo.outer_size.height == h + 4
        assert changes.region.y + changes.outer_size.height == bottom2
        # [2]/[3] border, then dragging far past the bottom keeps [3] at its minimum
        y = changes.outer_size.height - 1
        last = SIZE[1] - 2 - changes.region.y  # the screen's last panel row
        await pilot.mouse_down("#changes", offset=(5, y))
        await pilot.hover("#changes", offset=(5, last))
        await pilot.mouse_up("#changes", offset=(5, last))
        await pilot.pause()
        assert graph.outer_size.height == 3
        # double-click a border resets the layout
        await pilot.click("#changes", offset=(5, changes.outer_size.height - 1), times=2)
        await pilot.pause()
        assert app.query_one("#repo").styles.height.unit.name == "FRACTION"


async def test_border_click_is_not_a_tab_click(repos):
    app = GitpaneApp(list(repos))
    async with app.run_test(size=SIZE) as pilot:
        await settle(pilot, app)
        assert app.edge_at(app.query_one("#repo"), 15, 0) is None  # title row of [1]: tabs, not a border
        assert app.edge_at(app.query_one("#changes"), 15, 0) == "h1"
        assert app.edge_at(app.query_one("#view"), 0, 10) == "v"


async def test_arrows_switch_tabs_when_branch_list_scrolls(repos):
    a, _ = repos
    for i in range(30):
        sh(a, "branch", f"topic-{i:02}")
    app = GitpaneApp(list(repos))
    async with app.run_test(size=SIZE) as pilot:
        await settle(pilot, app)
        await pilot.press("1")
        await pilot.pause()
        await pilot.press("right")
        await settle(pilot, app)
        assert app.tab == "Branches" and len(app.rows("repo").items) > 30
        await pilot.press("right")
        await settle(pilot, app)
        assert app.tab == "Stash"
        await pilot.press("left")
        await settle(pilot, app)
        assert app.tab == "Branches"
