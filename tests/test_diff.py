from conftest import commit, sh, write

from gitpane import diff
from gitpane.diff import BINARY_NOTE, Source, change_starts, inline, load, side_by_side

OLD = ["a", "b", "c", "d"]
NEW = ["a", "B", "c", "e", "f"]


def test_side_by_side_alignment():
    rows = side_by_side(OLD, NEW)
    assert [r.kind for r in rows] == ["same", "changed", "same", "changed", "added"]
    assert [(r.old_no, r.new_no) for r in rows] == [(1, 1), (2, 2), (3, 3), (4, 4), (None, 5)]


def test_side_by_side_removed_gap():
    rows = side_by_side(["a", "x", "y", "b"], ["a", "b"])
    assert [r.kind for r in rows] == ["same", "removed", "removed", "same"]
    assert rows[1].new is None and rows[1].new_no is None


def test_inline_order():
    rows = inline(OLD, NEW)
    assert [r.kind for r in rows] == ["same", "removed", "added", "same", "removed", "added", "added"]


def test_change_starts():
    assert change_starts(side_by_side(OLD, NEW)) == [1, 3]
    assert change_starts(inline(OLD, NEW)) == [1, 4]


def test_load_unstaged_and_staged(make_repo):
    repo = make_repo()
    commit(repo, {"f.txt": "1\n2\n"})
    write(repo, {"f.txt": "1\n2\n3\n"})
    sh(repo, "add", "f.txt")
    write(repo, {"f.txt": "1\n2\n3\n4\r\n"})
    assert load(repo, Source("staged", "f.txt")) == diff.Loaded(["1", "2"], ["1", "2", "3"])
    assert load(repo, Source("unstaged", "f.txt")) == diff.Loaded(["1", "2", "3"], ["1", "2", "3", "4"])


def test_load_unborn_staged_and_untracked(make_repo):
    repo = make_repo()
    write(repo, {"n.txt": "x\n", "u.txt": "y\n"})
    sh(repo, "add", "n.txt")
    assert load(repo, Source("staged", "n.txt")).old is None
    assert load(repo, Source("unstaged", "u.txt")) == diff.Loaded(None, ["y"])


def test_load_rename_uses_orig(make_repo):
    repo = make_repo()
    commit(repo, {"old name.txt": "1\n"})
    sh(repo, "mv", "old name.txt", "new name.txt")
    got = load(repo, Source("staged", "new name.txt", orig="old name.txt"))
    assert got.old == ["1"] and got.new == ["1"]


def test_load_binary_note(make_repo):
    repo = make_repo()
    (repo / "b.bin").write_bytes(b"\x00\x01\x02")
    assert load(repo, Source("unstaged", "b.bin")).note == BINARY_NOTE


def test_load_large_truncates(make_repo):
    repo = make_repo()
    write(repo, {"big.txt": "x\n" * (diff.MAX_LINES + 5)})
    got = load(repo, Source("unstaged", "big.txt"))
    assert len(got.new) == diff.MAX_LINES and got.note == diff.TRUNCATED_NOTE


def test_load_stash_untracked_and_commit(make_repo):
    repo = make_repo()
    root = commit(repo, {"a": "1\n"})
    h = commit(repo, {"a": "2\n"})
    got = load(repo, Source("commit", "a", old_rev=root, new_rev=h))
    assert (got.old, got.new) == (["1"], ["2"])
    write(repo, {"u.txt": "u\n"})
    sh(repo, "stash", "push", "-q", "-u")
    got = load(repo, Source("stash", "u.txt", old_rev=None, new_rev="stash@{0}^3"))
    assert (got.old, got.new) == (None, ["u"])
