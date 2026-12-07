from pathlib import Path

from conftest import commit, sh, write

from gitpane.reads import (
    read_branches,
    read_commit_files,
    read_commit_message,
    read_log,
    read_stash_files,
    read_stashes,
    read_status,
)


def by_path(status):
    return {c.path: c for c in status.changes}


def test_status_groups(make_repo):
    repo = make_repo()
    commit(repo, {"b.txt": "1\n", "old.txt": "keep\n"})
    write(repo, {"a.txt": "new\n", "b.txt": "2\n"})
    sh(repo, "add", "a.txt", "b.txt")
    write(repo, {"b.txt": "3\n", "c d.txt": "u\n"})
    sh(repo, "mv", "old.txt", "new.txt")
    st = read_status(repo)
    c = by_path(st)
    assert c["a.txt"].staged == "A" and c["a.txt"].unstaged is None
    assert c["b.txt"].staged == "M" and c["b.txt"].unstaged == "M"
    assert c["c d.txt"].unstaged == "U" and c["c d.txt"].staged is None
    assert c["new.txt"].staged == "R" and c["new.txt"].orig == "old.txt"
    assert st.branch == "main" and not st.detached and not st.unborn


def test_status_unborn(make_repo):
    repo = make_repo()
    write(repo, {"x": "1\n"})
    st = read_status(repo)
    assert st.unborn and st.branch == "main" and st.head is None
    assert by_path(st)["x"].unstaged == "U"


def test_status_detached(make_repo):
    repo = make_repo()
    h = commit(repo, {"a": "1\n"})
    sh(repo, "checkout", "-q", "--detach")
    st = read_status(repo)
    assert st.detached and st.head == h[:7] and st.branch is None


def test_ahead_behind(make_repo, tmp_path: Path):
    repo = make_repo()
    commit(repo, {"a": "1\n"})
    bare = tmp_path / "remote.git"
    sh(tmp_path, "init", "-q", "--bare", str(bare))
    sh(repo, "remote", "add", "origin", str(bare))
    sh(repo, "push", "-q", "-u", "origin", "main")
    commit(repo, {"a": "2\n"})
    st = read_status(repo)
    assert (st.ahead, st.behind, st.upstream) == (1, 0, "origin/main")


def test_branches_order(make_repo, tmp_path: Path):
    repo = make_repo()
    commit(repo, {"a": "1\n"})
    sh(repo, "branch", "feat")
    bare = tmp_path / "remote.git"
    sh(tmp_path, "init", "-q", "--bare", str(bare))
    sh(repo, "remote", "add", "origin", str(bare))
    sh(repo, "push", "-q", "origin", "main")
    sh(repo, "remote", "set-head", "origin", "main")
    names = [(b.name, b.remote, b.current) for b in read_branches(repo)]
    assert names == [("feat", False, False), ("main", False, True), ("origin/main", True, False)]
    rb = read_branches(repo)[-1]
    assert rb.remote_name == "origin" and rb.short == "main"


def test_stashes_and_files_include_untracked(make_repo):
    repo = make_repo()
    commit(repo, {"a": "1\n"})
    write(repo, {"a": "2\n", "new.txt": "n\n"})
    sh(repo, "stash", "push", "-q", "-u", "-m", "wip")
    stashes = read_stashes(repo)
    assert len(stashes) == 1 and stashes[0].ref == "stash@{0}" and "wip" in stashes[0].message
    files = {f.path: f for f in read_stash_files(repo, "stash@{0}")}
    assert files["a"].code == "M" and not files["a"].untracked_stash
    assert files["new.txt"].code == "A" and files["new.txt"].untracked_stash


def test_log_refs_and_parents(make_repo):
    repo = make_repo()
    commit(repo, {"a": "1\n"}, "base")
    sh(repo, "switch", "-q", "-c", "feat")
    commit(repo, {"b": "1\n"}, "on feat")
    sh(repo, "switch", "-q", "main")
    commit(repo, {"c": "1\n"}, "on main")
    sh(repo, "merge", "-q", "--no-edit", "feat")
    sh(repo, "tag", "v1")
    log = read_log(repo, 0, 50)
    top = log[0]
    assert len(top.parents) == 2
    kinds = {(r.name, r.kind) for r in top.refs}
    assert ("main", "head") in kinds and ("v1", "tag") in kinds
    assert any(("feat", "local") in {(r.name, r.kind) for r in c.refs} for c in log)
    assert len(read_log(repo, 1, 2)) == 2


def test_log_unborn_empty(make_repo):
    assert read_log(make_repo(), 0, 10) == []


def test_commit_files_root_and_rename(make_repo):
    repo = make_repo()
    root = commit(repo, {"a.txt": "1\n2\n3\n4\n5\n"})
    assert [(f.path, f.code) for f in read_commit_files(repo, root, None)] == [("a.txt", "A")]
    sh(repo, "mv", "a.txt", "b.txt")
    h = commit(repo, {})
    files = read_commit_files(repo, h, root)
    assert [(f.path, f.orig, f.code) for f in files] == [("b.txt", "a.txt", "R")]
    assert read_commit_message(repo, h).startswith(f"commit {h}")


def test_upstream_gone(make_repo, tmp_path: Path):
    repo = make_repo()
    commit(repo, {"a": "1\n"})
    bare = tmp_path / "remote.git"
    sh(tmp_path, "init", "-q", "--bare", str(bare))
    sh(repo, "remote", "add", "origin", str(bare))
    sh(repo, "push", "-q", "-u", "origin", "main:gone")
    sh(repo, "branch", "-q", "--set-upstream-to=origin/gone")
    assert not read_status(repo).upstream_gone
    sh(repo, "update-ref", "-d", "refs/remotes/origin/gone")
    assert read_status(repo).upstream_gone


def test_stash_files_without_untracked(make_repo):
    repo = make_repo()
    commit(repo, {"x": "0\n"})
    commit(repo, {"a": "1\n"})
    write(repo, {"a": "2\n"})
    sh(repo, "stash", "push", "-q", "-m", "plain")
    assert [(f.path, f.code) for f in read_stash_files(repo, "stash@{0}")] == [("a", "M")]
