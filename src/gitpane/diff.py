"""Load the two versions of a file and align them into rows for the View panel."""

from __future__ import annotations

import difflib
import stat
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from .gitcli import GitError, git_bytes

MAX_LINES = 20_000
MAX_BYTES = 2 * 1024 * 1024
BINARY_NOTE = "Binary file — not shown"
TRUNCATED_NOTE = f"Showing the first {MAX_LINES} lines"


@dataclass(frozen=True)
class Source:
    """What to compare.

    kind "unstaged": index -> working copy; "staged": HEAD -> index;
    "stash" / "commit": old_rev:orig_or_path -> new_rev:path (old_rev None = new file).
    """

    kind: Literal["unstaged", "staged", "stash", "commit"]
    path: str
    orig: str | None = None
    old_rev: str | None = None
    new_rev: str | None = None

    @property
    def old_path(self) -> str:
        return self.orig or self.path


@dataclass(frozen=True)
class Loaded:
    old: list[str] | None
    new: list[str] | None
    note: str | None = None


@dataclass(frozen=True)
class Row:
    kind: Literal["same", "removed", "added", "changed"]
    old_no: int | None
    old: str | None
    new_no: int | None
    new: str | None


def _blob(repo: Path, spec: str) -> bytes | None:
    try:
        return git_bytes(repo, "cat-file", "blob", spec)
    except GitError:
        return None


def _file(repo: Path, path: str) -> bytes | None:
    p = repo / path
    try:
        if not p.is_file():
            return None
        with p.open("rb") as f:
            return f.read(MAX_BYTES + 1)  # enough for _lines to see it is too big; never the whole file
    except OSError:
        return None


def _lines(data: bytes | None) -> tuple[list[str] | None, str | None]:
    if data is None:
        return None, None
    if b"\0" in data[:8000]:
        return [], BINARY_NOTE
    note = None
    if len(data) > MAX_BYTES:
        data = data[:MAX_BYTES]
        note = TRUNCATED_NOTE
    text = data.decode("utf-8", "replace")
    lines = text.split("\n")
    if lines and lines[-1] == "":
        lines.pop()
    lines = [line[:-1] if line.endswith("\r") else line for line in lines]
    if len(lines) > MAX_LINES:
        lines = lines[:MAX_LINES]
        note = TRUNCATED_NOTE
    return lines, note


def load(repo: Path, src: Source) -> Loaded:
    if src.kind == "unstaged":
        old_b, new_b = _blob(repo, f":{src.path}"), _file(repo, src.path)
    elif src.kind == "staged":
        old_b, new_b = _blob(repo, f"HEAD:{src.old_path}"), _blob(repo, f":{src.path}")
    else:
        old_b = _blob(repo, f"{src.old_rev}:{src.old_path}") if src.old_rev else None
        new_b = _blob(repo, f"{src.new_rev}:{src.path}") if src.new_rev else None
    old, n1 = _lines(old_b)
    new, n2 = _lines(new_b)
    if BINARY_NOTE in (n1, n2):
        return Loaded([], [], BINARY_NOTE)
    return Loaded(old, new, n1 or n2)


def vimdiff_files(repo: Path, src: Source, tmp: Path) -> tuple[Path, Path]:
    """The two files for `vim -d`: the old side as a read-only copy; the new side is the
    working file itself (editable), except for commit / stash diffs, where it is a copy too."""

    def copy(side: str, data: bytes | None) -> Path:
        p = tmp / side / Path(src.path).name  # the real name keeps vim's syntax highlighting
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(data or b"")
        p.chmod(stat.S_IREAD)
        return p

    if src.kind == "unstaged":
        return copy("index", _blob(repo, f":{src.path}")), repo / src.path
    if src.kind == "staged":
        return copy("HEAD", _blob(repo, f"HEAD:{src.old_path}")), repo / src.path
    old = _blob(repo, f"{src.old_rev}:{src.old_path}") if src.old_rev else None
    new = _blob(repo, f"{src.new_rev}:{src.path}") if src.new_rev else None
    return copy("old", old), copy("new", new)


def _opcodes(old: list[str], new: list[str]):
    return difflib.SequenceMatcher(None, old, new, autojunk=False).get_opcodes()


def side_by_side(old: list[str], new: list[str]) -> list[Row]:
    rows: list[Row] = []
    for tag, i1, i2, j1, j2 in _opcodes(old, new):
        if tag == "equal":
            rows += [Row("same", i + 1, old[i], j + 1, new[j]) for i, j in zip(range(i1, i2), range(j1, j2))]
            continue
        n_old, n_new = i2 - i1, j2 - j1
        for k in range(max(n_old, n_new)):
            i, j = i1 + k, j1 + k
            if k < n_old and k < n_new:
                rows.append(Row("changed", i + 1, old[i], j + 1, new[j]))
            elif k < n_old:
                rows.append(Row("removed", i + 1, old[i], None, None))
            else:
                rows.append(Row("added", None, None, j + 1, new[j]))
    return rows


def inline(old: list[str], new: list[str]) -> list[Row]:
    rows: list[Row] = []
    for tag, i1, i2, j1, j2 in _opcodes(old, new):
        if tag == "equal":
            rows += [Row("same", i + 1, old[i], j + 1, new[j]) for i, j in zip(range(i1, i2), range(j1, j2))]
            continue
        rows += [Row("removed", i + 1, old[i], None, None) for i in range(i1, i2)]
        rows += [Row("added", None, None, j + 1, new[j]) for j in range(j1, j2)]
    return rows


def change_starts(rows: list[Row]) -> list[int]:
    starts = []
    prev_same = True
    for idx, row in enumerate(rows):
        same = row.kind == "same"
        if not same and prev_same:
            starts.append(idx)
        prev_same = same
    return starts
