"""Find the repositories to list: the one we are in, and those below us."""

from __future__ import annotations

from pathlib import Path

from .gitcli import GitError, git

SKIP = {"node_modules", ".venv", "venv", "__pycache__", "target", "dist", "build"}


def _toplevel(path: Path) -> Path | None:
    try:
        out = git(path, "rev-parse", "--show-toplevel").strip()
    except (GitError, OSError):
        return None
    return Path(out).resolve() if out else None


def _below(root: Path, depth: int) -> list[Path]:
    found: list[Path] = []
    if depth <= 0:
        return found
    try:
        children = sorted(root.iterdir())
    except OSError:  # unreadable folder (permissions, vanished): skip it
        return found
    for child in children:
        if child.name.startswith(".") or child.name in SKIP:
            continue
        try:
            if not child.is_dir():
                continue
            is_repo = (child / ".git").exists()
        except OSError:
            continue
        if is_repo:
            found.append(child.resolve())
        else:
            found.extend(_below(child, depth - 1))
    return found


def discover(cwd: Path, depth: int = 2) -> list[Path]:
    cwd = cwd.resolve()
    result: list[Path] = []
    top = _toplevel(cwd)
    if top is not None:
        result.append(top)
    for repo in sorted(_below(cwd, depth)):
        if repo not in result:
            result.append(repo)
    return result
