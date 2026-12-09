"""[2] Changes: tree view, the commit box and stash options."""

from __future__ import annotations

from conftest import commit, init, sh, write
from test_app import SIZE, ids, settle, titles

from gitpane.app import GitpaneApp, tree_rows
from gitpane.reads import read_status
from gitpane.widgets.dialogs import ConfirmDialog


def test_tree_rows_compact_folders_and_fold():
    paths = ["src/pkg/core/a.py", "src/pkg/core/b.py", "src/x.py", "top.txt"]
    assert tree_rows(paths, lambda d: False) == [
        ("dir", 0, "src", "src"),
        ("dir", 1, "src/pkg/core", "pkg/core"),  # pkg holds only core: one row
        ("file", 2, "src/pkg/core/a.py", "a.py"),
        ("file", 2, "src/pkg/core/b.py", "b.py"),
        ("file", 1, "src/x.py", "x.py"),
        ("file", 0, "top.txt", "top.txt"),
    ]
    assert tree_rows(["a/b/c.txt"], lambda d: False)[0] == ("dir", 0, "a/b", "a/b")
    assert tree_rows(paths, lambda d: d == "src") == [("dir", 0, "src", "src"), ("file", 0, "top.txt", "top.txt")]


async def test_changes_tree_fold_stage_and_discard_folder(make_repo):
    repo = make_repo()
    commit(repo, {"src/a.py": "a\n", "src/b.py": "b\n", "top.txt": "t\n"})
    write(repo, {"src/a.py": "A\n", "src/b.py": "B\n", "top.txt": "T\n"})
    app = GitpaneApp([repo])
    async with app.run_test(size=SIZE) as pilot:
        await settle(pilot, app)
        await pilot.press("2", "t")
        assert titles(app)["changes"] == "[2]─Changes ─ tree"
        assert "List view: t" in app.keys_text
        assert ids(app, "changes") == ["hdr:U", "dU:src", "U:src/a.py", "U:src/b.py", "U:top.txt"]
        app.rows("changes").select(1)
        await pilot.press("enter")
        assert ids(app, "changes") == ["hdr:U", "dU:src", "U:top.txt"]
        assert "▸ src" in app.rows("changes").current.left.plain
        await pilot.press("enter", "space")  # unfold, then stage the whole folder
        await settle(pilot, app, flows=True)
        st = read_status(repo)
        assert {c.path for c in st.changes if c.staged} == {"src/a.py", "src/b.py"}
        assert ids(app, "changes")[:4] == ["hdr:S", "dS:src", "S:src/a.py", "S:src/b.py"]
        app.rows("changes").select(1)
        await pilot.press("d")
        await pilot.pause()
        assert isinstance(app.screen, ConfirmDialog)
        await pilot.press("enter")
        await settle(pilot, app, flows=True)
        assert (repo / "src/a.py").read_text() == "a\n" and (repo / "top.txt").read_text() == "T\n"
        await pilot.press("t")
        assert titles(app)["changes"] == "[2]─Changes ─ list"
