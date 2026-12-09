from pathlib import Path

import pytest
from conftest import commit, sh, write

from gitpane import actions as A
from gitpane.gitcli import GitError
from gitpane.reads import read_branches, read_status


def change(repo, path):
    return next(c for c in read_status(repo).changes if c.path == path)


def test_stage_and_unstage(make_repo):
    repo = make_repo()
    commit(repo, {"a": "1\n"})
    write(repo, {"a": "2\n"})
    A.run_quiet(repo, A.stage([change(repo, "a")]))
    assert change(repo, "a").staged == "M"
    A.run_quiet(repo, A.unstage([change(repo, "a")], unborn=False))
    c = change(repo, "a")
    assert c.staged is None and c.unstaged == "M"


def test_unstage_unborn(make_repo):
    repo = make_repo()
    write(repo, {"n": "1\n"})
    sh(repo, "add", "n")
    A.run_quiet(repo, A.unstage([change(repo, "n")], unborn=True))
    assert change(repo, "n").unstaged == "U"


def test_discard_unstaged_keeps_staged(make_repo):
    repo = make_repo()
    commit(repo, {"a": "1\n"})
    write(repo, {"a": "2\n"})
    sh(repo, "add", "a")
    write(repo, {"a": "3\n"})
    A.run_quiet(repo, A.discard(change(repo, "a"), staged_entry=False))
    assert (repo / "a").read_text() == "2\n"
    assert change(repo, "a").staged == "M"


def test_discard_staged_entry_restores_head(make_repo):
    repo = make_repo()
    commit(repo, {"a": "1\n"})
    write(repo, {"a": "2\n"})
    sh(repo, "add", "a")
    write(repo, {"a": "3\n"})
    A.run_quiet(repo, A.discard(change(repo, "a"), staged_entry=True))
    assert (repo / "a").read_text() == "1\n" and read_status(repo).changes == []


def test_discard_untracked_deletes(make_repo):
    repo = make_repo()
    commit(repo, {"a": "1\n"})
    write(repo, {"u x.txt": "u\n"})
    A.run_quiet(repo, A.discard(change(repo, "u x.txt"), staged_entry=False))
    assert not (repo / "u x.txt").exists()


def test_discard_staged_new_file_deletes(make_repo):
    repo = make_repo()
    commit(repo, {"a": "1\n"})
    write(repo, {"n": "1\n"})
    sh(repo, "add", "n")
    A.run_quiet(repo, A.discard(change(repo, "n"), staged_entry=True))
    assert not (repo / "n").exists() and read_status(repo).changes == []


def test_discard_staged_rename(make_repo):
    repo = make_repo()
    commit(repo, {"old": "1\n"})
    sh(repo, "mv", "old", "new")
    A.run_quiet(repo, A.discard(change(repo, "new"), staged_entry=True))
    assert (repo / "old").exists() and not (repo / "new").exists()
    assert read_status(repo).changes == []


def test_discard_all_removes_untracked(make_repo):
    repo = make_repo()
    commit(repo, {"a": "1\n"})
    write(repo, {"a": "2\n", "d/u": "u\n", "s": "s\n"})
    sh(repo, "add", "s")
    A.run_quiet(repo, A.discard_all(unborn=False))
    assert read_status(repo).changes == [] and not (repo / "d").exists()


def test_discard_all_unborn(make_repo):
    repo = make_repo()
    write(repo, {"a": "1\n", "b": "2\n"})
    sh(repo, "add", "a")
    A.run_quiet(repo, A.discard_all(unborn=True))
    assert read_status(repo).changes == []


def test_stash_all_includes_untracked(make_repo):
    repo = make_repo()
    commit(repo, {"a": "1\n"})
    write(repo, {"a": "2\n", "u": "u\n"})
    A.run_quiet(repo, A.stash_all())
    assert read_status(repo).changes == []
    A.run_quiet(repo, A.pop("stash@{0}"))
    assert (repo / "u").exists() and (repo / "a").read_text() == "2\n"


def test_switch_remote_creates_tracking(make_repo, tmp_path: Path):
    repo = make_repo()
    commit(repo, {"a": "1\n"})
    sh(repo, "branch", "feat")
    bare = tmp_path / "r.git"
    sh(tmp_path, "init", "-q", "--bare", str(bare))
    sh(repo, "remote", "add", "origin", str(bare))
    sh(repo, "push", "-q", "origin", "feat")
    sh(repo, "branch", "-D", "feat")
    rb = next(b for b in read_branches(repo) if b.name == "origin/feat")
    A.run_quiet(repo, A.switch(rb, locals={"main"}))
    st = read_status(repo)
    assert st.branch == "feat" and st.upstream == "origin/feat"


def test_delete_current_refused(make_repo):
    repo = make_repo()
    commit(repo, {"a": "1\n"})
    main = read_branches(repo)[0]
    with pytest.raises(A.Refused):
        A.delete_branch(main, current="main")


def test_sync_detached_refused(make_repo):
    repo = make_repo()
    commit(repo, {"a": "1\n"})
    sh(repo, "checkout", "-q", "--detach")
    with pytest.raises(A.Refused, match="detached"):
        A.sync(read_status(repo))


def test_run_quiet_stops_on_error(make_repo):
    repo = make_repo()
    commit(repo, {"a": "1\n"})
    sh(repo, "switch", "-q", "-c", "other")
    commit(repo, {"a": "2\n"})
    sh(repo, "switch", "-q", "main")
    write(repo, {"a": "local\n"})
    with pytest.raises(GitError) as e:
        A.run_quiet(repo, [A.Action(["switch", "other"]), A.Action(["branch", "never"])])
    assert e.value.message
    assert "never" not in sh(repo, "branch")


def test_revert_merge_uses_mainline():
    assert A.revert("abc", merge=True)[0].args == ["revert", "--no-edit", "-m", "1", "abc"]


def test_run_in_terminal_returns_last_line(make_repo, capfd):
    repo = make_repo()
    commit(repo, {"a": "1\n"})
    write(repo, {"a": "2\n"})
    sh(repo, "add", "a")
    code, last = A.run_in_terminal(repo, A.commit("x")[0])
    assert code == 0 and "1 file changed" in last


def test_glob_characters_are_literal(make_repo):
    repo = make_repo()
    commit(repo, {"pages/[id].tsx": "1\n", "pages/i.tsx": "1\n", "pages/d.tsx": "1\n"})
    write(repo, {"pages/[id].tsx": "2\n", "pages/i.tsx": "keep\n", "x[12].txt": "u\n", "x1.txt": "u\n"})
    A.run_quiet(repo, A.discard(change(repo, "pages/[id].tsx"), staged_entry=False))
    A.run_quiet(repo, A.discard(change(repo, "x[12].txt"), staged_entry=False))
    assert (repo / "pages/[id].tsx").read_text() == "1\n"
    assert (repo / "pages/i.tsx").read_text() == "keep\n"
    assert (repo / "x1.txt").exists() and not (repo / "x[12].txt").exists()


def test_stage_renamed_then_edited(make_repo):
    repo = make_repo()
    body = "".join(f"line {i}\n" for i in range(20))
    commit(repo, {"old.txt": body})
    sh(repo, "mv", "old.txt", "new.txt")
    write(repo, {"new.txt": body + "one more\n"})
    A.run_quiet(repo, A.stage([change(repo, "new.txt")]))
    c = change(repo, "new.txt")
    assert c.staged == "R" and c.unstaged is None


def test_discard_ignored_staged_new_file(make_repo):
    repo = make_repo()
    commit(repo, {".gitignore": "*.log\n"})
    write(repo, {"a.log": "x\n"})
    sh(repo, "add", "-f", "a.log")
    A.run_quiet(repo, A.discard(change(repo, "a.log"), staged_entry=True))
    assert not (repo / "a.log").exists()


def test_error_line_prefers_error_over_hint_and_aborting(make_repo):
    repo = make_repo()
    commit(repo, {"a": "1\n"})
    sh(repo, "switch", "-q", "-c", "other")
    commit(repo, {"a": "2\n"})
    sh(repo, "switch", "-q", "main")
    write(repo, {"a": "local\n"})
    with pytest.raises(GitError) as e:
        A.run_quiet(repo, A.switch(read_branches(repo)[1], set()))
    assert e.value.message.startswith("error:") and "overwritten" in e.value.message
    sh(repo, "checkout", "-q", "--", "a")
    with pytest.raises(GitError) as e:
        A.run_quiet(repo, A.delete_branch(read_branches(repo)[1], current="main"))
    assert "not fully merged" in e.value.message


def test_commit_result_line_skips_create_mode(make_repo):
    repo = make_repo()
    commit(repo, {"a": "1\n"})
    write(repo, {"b": "new\n"})
    sh(repo, "add", "b")
    code, last = A.run_in_terminal(repo, A.commit("add b")[0])
    assert code == 0 and "1 file changed" in last and "create mode" not in last


@pytest.mark.parametrize(
    "remote,url",
    [
        ("git@github.com:o/r.git", "https://github.com/o/r/commit/h"),
        ("https://github.com/o/r.git", "https://github.com/o/r/commit/h"),
        ("https://user:tok@github.com/o/r/", "https://github.com/o/r/commit/h"),
        ("ssh://git@github.com:22/o/r.git", "https://github.com/o/r/commit/h"),
        ("C:/repos/r", None),
        ("/srv/r.git", None),
    ],
)
def test_commit_url(remote, url):
    assert A.commit_url(remote, "h") == url


def test_sync_without_upstream_refused(make_repo):
    repo = make_repo()
    commit(repo, {"a": "1\n"})
    with pytest.raises(A.Refused, match="no upstream"):
        A.sync(read_status(repo))


def test_branch_name_with_line_separator(make_repo):
    repo = make_repo()
    commit(repo, {"a": "1\n"})
    sh(repo, "branch", "odd name")
    assert "odd name" in [b.name for b in read_branches(repo)]


@pytest.mark.parametrize("unborn", [False, True])
def test_stage_and_unstage_all_without_path_lists(make_repo, unborn):
    repo = make_repo()
    if not unborn:
        commit(repo, {"a": "1\n"})
    write(repo, {"a": "2\n", "b": "new\n"})
    A.run_quiet(repo, A.stage_all())
    assert all(c.staged and not c.unstaged for c in read_status(repo).changes)
    A.run_quiet(repo, A.unstage_all(unborn))
    assert all(c.unstaged and not c.staged for c in read_status(repo).changes)


def test_missing_git_is_a_git_error(make_repo, monkeypatch):
    repo = make_repo()

    def no_git(*a, **kw):
        raise FileNotFoundError("git")

    monkeypatch.setattr(A.subprocess, "run", no_git)
    with pytest.raises(GitError, match="could not run git"):
        A.run_quiet(repo, A.fetch())
