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


def _with_remote(make_repo, tmp_path):
    remote = tmp_path / "remote.git"
    sh(tmp_path, "init", "-q", "--bare", "-b", "main", str(remote))
    repo = make_repo()
    commit(repo, {"a.txt": "a\n"}, "first\n\nBody line one.\nBody line two.")
    sh(repo, "remote", "add", "origin", str(remote))
    sh(repo, "push", "-q", "-u", "origin", "main")
    return repo, remote


async def test_typing_in_the_box_does_not_trigger_keys(make_repo):
    repo = make_repo()
    commit(repo, {"a.txt": "a\n"})
    write(repo, {"a.txt": "b\n"})
    app = GitpaneApp([repo])
    async with app.run_test(size=SIZE) as pilot:
        await settle(pilot, app)
        await pilot.press("c", *"1q/:Rs d", "escape")
        assert app.is_running and app.commit_input.value == "1q/:Rs d"
        assert app.focused.id == "changes-list"


async def test_commit_and_push(make_repo, tmp_path):
    repo, remote = _with_remote(make_repo, tmp_path)
    write(repo, {"a.txt": "b\n"})
    sh(repo, "add", "a.txt")
    app = GitpaneApp([repo])
    async with app.run_test(size=SIZE) as pilot:
        await settle(pilot, app)
        await pilot.press("C")
        assert "Commit & push: enter" in app.keys_text
        await pilot.press(*"second", "enter")
        await settle(pilot, app, flows=True)
        assert sh(remote, "log", "-1", "--format=%s").strip() == "second"
        assert app.commit_mode == "commit"


async def test_amend_keeps_body_and_warns_when_pushed(make_repo, tmp_path):
    repo, _ = _with_remote(make_repo, tmp_path)
    app = GitpaneApp([repo])
    async with app.run_test(size=SIZE) as pilot:
        await settle(pilot, app)
        await pilot.press("a")
        assert app.commit_input.value == "first" and "Amend last commit: enter" in app.keys_text
        await pilot.press("ctrl+u", *"renamed", "enter")  # ctrl+u clears the line
        await pilot.pause()
        assert isinstance(app.screen, ConfirmDialog)  # the commit is already on origin/main
        await pilot.press("escape")
        await settle(pilot, app, flows=True)
        assert sh(repo, "log", "-1", "--format=%s").strip() == "first"
        await pilot.press("enter")
        await pilot.pause()
        await pilot.press("enter")
        await settle(pilot, app, flows=True)
        assert sh(repo, "log", "-1", "--format=%B").strip() == "renamed\n\nBody line one.\nBody line two."


async def test_amend_unchanged_subject_keeps_whole_message(make_repo):
    repo = make_repo()
    commit(repo, {"a.txt": "a\n"}, "subject\n\nbody")
    write(repo, {"b.txt": "b\n"})
    sh(repo, "add", "b.txt")
    app = GitpaneApp([repo])
    async with app.run_test(size=SIZE) as pilot:
        await settle(pilot, app)
        await pilot.press("a", "enter")  # not pushed: no confirmation
        await settle(pilot, app, flows=True)
        assert sh(repo, "log", "-1", "--format=%B").strip() == "subject\n\nbody"
        assert "b.txt" in sh(repo, "show", "--name-only", "--format=", "HEAD")
        assert sh(repo, "rev-list", "--count", "HEAD").strip() == "1"


async def test_stash_only_staged_or_tracked_then_apply(make_repo):
    repo = make_repo()
    commit(repo, {"a.txt": "a\n", "b.txt": "b\n"})
    write(repo, {"a.txt": "A\n", "b.txt": "B\n", "u.txt": "u\n"})
    sh(repo, "add", "a.txt")
    app = GitpaneApp([repo])
    async with app.run_test(size=SIZE) as pilot:
        await settle(pilot, app)
        await pilot.press("s")
        await pilot.pause()
        await pilot.press("right", "right", "enter")  # Only staged
        await settle(pilot, app, flows=True)
        st = read_status(repo)
        assert {c.path for c in st.changes} == {"b.txt", "u.txt"}
        await pilot.press("2", "s")
        await pilot.pause()
        await pilot.press("right", "enter")  # Only tracked
        await settle(pilot, app, flows=True)
        assert {c.path for c in read_status(repo).changes} == {"u.txt"}
        assert len(sh(repo, "stash", "list").splitlines()) == 2
        await pilot.press("1", "left")
        await settle(pilot, app)
        await pilot.press("a")
        await pilot.pause()
        await pilot.press("enter")
        await settle(pilot, app, flows=True)
        assert {c.path for c in read_status(repo).changes} == {"b.txt", "u.txt"}
        assert len(sh(repo, "stash", "list").splitlines()) == 2  # apply keeps the stash
