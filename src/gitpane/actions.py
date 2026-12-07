"""Git commands that change things. Builders return Action lists; runners run them."""

from __future__ import annotations

import os
import shlex
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

from .gitcli import GitError, error_line, git, last_line
from .reads import Branch, FileChange, RepoStatus

PROMPT_OFF_HINT = "git needs a password or passphrase — set up an SSH agent or a credential manager"
PROMPT_OFF_ENV = {"GIT_SSH_COMMAND": "ssh -o BatchMode=yes"}


@dataclass(frozen=True)
class Action:
    args: list[str]
    prompts: bool = False  # may need the owner's terminal (passphrase, login, hooks, signing)


# Commands that name files take them literally: `pages/[id].tsx` must never match other
# files. (Not set globally: `git stash -u` relies on magic pathspecs internally.)
LIT = "--literal-pathspecs"


class Refused(Exception):
    """gitpane will not run this; `message` says why."""

    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.message = message


def _paths(changes: list[FileChange]) -> list[str]:
    out: list[str] = []
    for c in changes:
        for p in (c.orig, c.path):
            if p and p not in out:
                out.append(p)
    return out


def stage(changes: list[FileChange]) -> list[Action]:
    # Only the current paths: a staged rename's old path is already gone from disk and index.
    return [Action([LIT, "add", "-A", "--", *dict.fromkeys(c.path for c in changes)])]


def unstage(changes: list[FileChange], unborn: bool) -> list[Action]:
    if unborn:
        return [Action([LIT, "rm", "-q", "--cached", "-r", "--", *_paths(changes)])]
    return [Action([LIT, "restore", "--staged", "--", *_paths(changes)])]


def discard(change: FileChange, staged_entry: bool) -> list[Action]:
    p = change.path
    if not staged_entry:
        if change.unstaged == "U":
            return [Action([LIT, "clean", "-f", "--", p])]
        return [Action([LIT, "restore", "--worktree", "--", p])]
    if change.staged == "A":
        return [Action([LIT, "rm", "-q", "-f", "--", p])]
    if change.staged == "R" and change.orig:
        return [
            Action([LIT, "restore", "--source=HEAD", "--staged", "--worktree", "--", change.orig]),
            Action([LIT, "rm", "-q", "-f", "--", p]),
        ]
    return [Action([LIT, "restore", "--source=HEAD", "--staged", "--worktree", "--", p])]


def discard_all(unborn: bool) -> list[Action]:
    first = Action(["read-tree", "--empty"]) if unborn else Action(["reset", "-q", "--hard", "HEAD"])
    return [first, Action(["clean", "-f", "-d"])]


def commit(message: str) -> list[Action]:
    return [Action(["commit", "-m", message], prompts=True)]


def stash_all() -> list[Action]:
    return [Action(["stash", "push", "-u"])]


def pop(ref: str) -> list[Action]:
    return [Action(["stash", "pop", ref])]


def drop(ref: str) -> list[Action]:
    return [Action(["stash", "drop", ref])]


def switch(branch: Branch, locals: set[str]) -> list[Action]:
    if not branch.remote:
        return [Action(["switch", branch.name])]
    if branch.short in locals:
        return [Action(["switch", branch.short])]
    return [Action(["switch", "--track", branch.name])]


def create_branch(name: str) -> list[Action]:
    return [Action(["switch", "-c", name])]


def delete_branch(branch: Branch, current: str | None) -> list[Action]:
    if branch.remote:
        return [Action(["push", branch.remote_name or "origin", "--delete", branch.short], prompts=True)]
    if branch.name == current:
        raise Refused(f"You are on {branch.name}; switch to another branch first")
    return [Action(["branch", "-d", branch.name])]


def checkout_commit(hash: str) -> list[Action]:
    return [Action(["switch", "--detach", hash])]


def revert(hash: str, merge: bool) -> list[Action]:
    return [Action(["revert", "--no-edit", *(["-m", "1"] if merge else []), hash], prompts=True)]


def fetch() -> list[Action]:
    return [Action(["fetch", "--all"], prompts=True)]


def sync(status: RepoStatus) -> list[Action]:
    if status.detached:
        raise Refused("Sync needs a branch (HEAD is detached)")
    return [Action(["pull"], prompts=True), Action(["push"], prompts=True)]


def run_quiet(repo: Path, actions: list[Action], env: dict[str, str] | None = None) -> str:
    """Run without a terminal; stop at the first failure (GitError propagates)."""
    out = ""
    for action in actions:
        out = git(repo, *action.args, env=env)
    return last_line(out)


def run_in_terminal(repo: Path, action: Action) -> tuple[int, str]:
    """Run with the real terminal (call while the app is suspended).

    stdin is inherited so hooks can ask; ssh/credential/pinentry prompts use the tty.
    Output is echoed and its last non-empty line returned.
    """
    term = sys.__stdout__
    print(f"$ {shlex.join(['git', *action.args])}", file=term, flush=True)
    proc = subprocess.Popen(
        ["git", "-C", str(repo), *action.args],
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        env=dict(os.environ),
    )
    out: list[str] = []
    assert proc.stdout is not None
    for raw in proc.stdout:
        line = raw.decode("utf-8", "replace")
        print(line, end="", file=term, flush=True)
        out.append(line)
    code = proc.wait()
    text = "".join(out)
    return code, (last_line(text) if code == 0 else error_line(text))


__all__ = [
    "Action",
    "GitError",
    "PROMPT_OFF_ENV",
    "PROMPT_OFF_HINT",
    "Refused",
]
