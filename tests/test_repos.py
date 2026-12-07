from pathlib import Path

from conftest import init

from gitpane.repos import discover


def test_discover_inside_repo(make_repo):
    repo = make_repo("r")
    (repo / "sub").mkdir()
    assert discover(repo / "sub") == [repo.resolve()]


def test_discover_children(tmp_path: Path):
    root = tmp_path / "root"
    a = init(root / "a")
    b = init(root / "b")
    xy = init(root / "x" / "y")
    init(root / ".hidden" / "r")
    init(root / "node_modules" / "r")
    init(root / "q" / "w" / "deep")
    init(a / "nested")  # inside a found repo: not descended into
    assert discover(root) == [a.resolve(), b.resolve(), xy.resolve()]


def test_discover_none(tmp_path: Path):
    empty = tmp_path / "empty"
    empty.mkdir()
    assert discover(empty) == []


def test_discover_repo_first_then_children(tmp_path: Path):
    outer = init(tmp_path / "outer")
    inner = init(outer / "pkg" / "inner")
    assert discover(outer) == [outer.resolve(), inner.resolve()]


def test_discover_skips_unreadable_folders(tmp_path: Path):
    root = tmp_path / "home"
    a = init(root / "a")
    locked = root / "drive" / "data"
    locked.mkdir(parents=True)
    locked.chmod(0)
    try:
        assert discover(root) == [a.resolve()]
    finally:
        locked.chmod(0o755)
