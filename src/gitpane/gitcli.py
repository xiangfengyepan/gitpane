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


# Per-file detail lines git prints after a commit summary; not worth showing as the result.
DETAIL_PREFIXES = ("create mode ", "delete mode ", "mode change ", "rename ", "copy ", "rewrite ")


def last_line(text: str) -> str:
    """git's last meaningful output line (skips per-file `create mode …` style details)."""
    for line in reversed(text.splitlines()):
        line = line.strip()
        if line and not line.startswith(DETAIL_PREFIXES):
            return line
    return ""


def error_line(text: str) -> str:
    """The most useful line of git's error output: the first `error:`/`fatal:` line,
    else the last line that is not a `hint:`."""
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    for line in lines:
        if line.startswith(("error:", "fatal:")):
            return line
    rest = [line for line in lines if not line.startswith("hint:")]
    return rest[-1] if rest else (lines[-1] if lines else "")


def git_bytes(repo: Path, *args: str, env: dict[str, str] | None = None) -> bytes:
    try:
        proc = subprocess.run(
            ["git", "-C", str(repo), *args],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            env=_env(env),
        )
    except OSError as e:  # git missing, or a command line too long for the OS
        raise GitError(f"could not run git: {e}") from e
    if proc.returncode != 0:
        err = proc.stderr.decode("utf-8", "replace")
        msg = error_line(err) or error_line(proc.stdout.decode("utf-8", "replace"))
        raise GitError(msg or f"git {' '.join(args)} failed")
    return proc.stdout


def git(repo: Path, *args: str, env: dict[str, str] | None = None) -> str:
    return git_bytes(repo, *args, env=env).decode("utf-8", "surrogateescape")
