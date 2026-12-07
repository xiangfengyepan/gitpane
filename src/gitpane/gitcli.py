"""Run the owner's own `git` and turn failures into readable messages."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

QUIET_ENV = {"GIT_TERMINAL_PROMPT": "0", "GIT_OPTIONAL_LOCKS": "0", "LC_ALL": "C"}


class GitError(Exception):
    """git exited non-zero; `message` is git's last error line."""

    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.message = message


def _env(extra: dict[str, str] | None = None) -> dict[str, str]:
    env = dict(os.environ)
    env.update(QUIET_ENV)
    if extra:
        env.update(extra)
    return env


def last_line(text: str) -> str:
    for line in reversed(text.splitlines()):
        if line.strip():
            return line.strip()
    return ""


def git_bytes(repo: Path, *args: str, env: dict[str, str] | None = None) -> bytes:
    proc = subprocess.run(
        ["git", "-C", str(repo), *args],
        stdin=subprocess.DEVNULL,
        capture_output=True,
        env=_env(env),
    )
    if proc.returncode != 0:
        err = proc.stderr.decode("utf-8", "replace")
        msg = last_line(err) or last_line(proc.stdout.decode("utf-8", "replace"))
        raise GitError(msg or f"git {' '.join(args)} failed")
    return proc.stdout


def git(repo: Path, *args: str, env: dict[str, str] | None = None) -> str:
    return git_bytes(repo, *args, env=env).decode("utf-8", "surrogateescape")
