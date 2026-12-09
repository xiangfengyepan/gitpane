"""Git commands that change things. Builders return Action lists; runners run them."""

from __future__ import annotations

import os
import re
import shlex
import shutil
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


def stage_all() -> list[Action]:
    # No path list: thousands of files would overflow the OS command line.
    return [Action(["add", "-A"])]


def unstage_all(unborn: bool) -> list[Action]:
    if unborn:
        return [Action(["rm", "-q", "--cached", "-r", "."])]
    return [Action(["reset", "-q"])]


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


def commit_push(message: str, status: RepoStatus) -> list[Action]:
    if status.detached:
        raise Refused("Commit & push needs a branch (HEAD is detached)")
    if not status.upstream:
        raise Refused(f"{status.branch} has no upstream yet; publish it once with git push -u origin {status.branch}")
    return commit(message) + [Action(["push"], prompts=True)]


def amend(message: str | None, body: str = "") -> list[Action]:
    """Amend the last commit: None keeps its whole message; a new subject keeps the old body."""
    if message is None:
        return [Action(["commit", "--amend", "--no-edit"], prompts=True)]
    return [Action(["commit", "--amend", "-m", message, *(["-m", body] if body else [])], prompts=True)]


def stash_all() -> list[Action]:
    return [Action(["stash", "push", "-u"])]


def stash_tracked() -> list[Action]:
    return [Action(["stash", "push"])]


def stash_staged() -> list[Action]:
    return [Action(["stash", "push", "--staged"])]


def apply_stash(ref: str) -> list[Action]:
    return [Action(["stash", "apply", ref])]


def git_version(repo: Path) -> tuple[int, ...]:
    """git's version as numbers, e.g. (2, 43, 0); (0,) if it can't be read."""
    try:
        out = git(repo, "version")
    except GitError:
        return (0,)
    m = re.search(r"(\d+)\.(\d+)(?:\.(\d+))?", out)
    return tuple(int(g) for g in m.groups() if g) if m else (0,)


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
    if not status.upstream:
        raise Refused(f"{status.branch} has no upstream yet; publish it once with git push -u origin {status.branch}")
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
    try:
        proc = subprocess.Popen(
            ["git", "-C", str(repo), *action.args],
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            env=dict(os.environ),
        )
    except OSError as e:
        return 1, f"could not run git: {e}"
    out: list[str] = []
    assert proc.stdout is not None
    for raw in proc.stdout:
        line = raw.decode("utf-8", "replace")
        print(line, end="", file=term, flush=True)
        out.append(line)
    code = proc.wait()
    text = "".join(out)
    return code, (last_line(text) if code == 0 else error_line(text))


def find_vim() -> str | None:
    found = shutil.which("vim")
    git_exe = shutil.which("git")
    if not found and git_exe:  # Git for Windows ships vim even when it is not on PATH
        bundled = Path(git_exe).resolve().parents[1] / "usr" / "bin" / "vim.exe"
        found = str(bundled) if bundled.exists() else None
    return found


# https://host/owner/repo, ssh://user@host[:port]/owner/repo or user@host:owner/repo (".git" optional)
REMOTE_RE = re.compile(r"^(?:(?:https?|ssh)://)?(?:[^@/]+@)?([^/:@]+)(?::\d+)?[:/](.+?)(?:\.git)?/?$")


def commit_url(remote_url: str, hash: str) -> str | None:
    """The web page of commit `hash` (GitHub style) for a remote URL; None for a local path."""
    if "://" not in remote_url and "@" not in remote_url:
        return None  # a path such as /srv/repo.git or C:/repos/x
    m = REMOTE_RE.match(remote_url.strip())
    return f"https://{m[1]}/{m[2]}/commit/{hash}" if m else None


SHELL_TIMEOUT = 120  # seconds; the command has no terminal, so one that waits for input would hang
ANSI_RE = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)")


def shell_args(command: str) -> list[str]:
    if sys.platform == "win32":
        ps = shutil.which("pwsh") or shutil.which("powershell")
        if ps:  # UTF-8 out, so git's own UTF-8 output survives the pipe
            return [ps, "-NoProfile", "-NonInteractive", "-Command",
                    f"[Console]::OutputEncoding = [Text.Encoding]::UTF8; {command}"]
        return ["cmd", "/c", command]
    return [os.environ.get("SHELL") or "/bin/sh", "-c", command]


def run_shell(repo: Path, command: str) -> tuple[int | None, str]:
    """Run a command line in `repo` without a terminal. Returns the exit code (None if it
    timed out) and its output, stdout and stderr together, without colour codes."""
    try:
        proc = subprocess.run(
            shell_args(command),
            cwd=repo,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            env={**os.environ, "GIT_TERMINAL_PROMPT": "0"},
            timeout=SHELL_TIMEOUT,
        )
        code, raw = proc.returncode, proc.stdout
    except subprocess.TimeoutExpired as e:
        code, raw = None, e.output or b""
    except OSError as e:
        return 1, str(e)
    text = ANSI_RE.sub("", raw.decode("utf-8", "replace"))
    # Progress lines redraw themselves with \r: keep what each line ended as.
    return code, "\n".join(line.rstrip("\r").rsplit("\r", 1)[-1] for line in text.split("\n"))


def wait_key(message: str) -> None:
    """Show a failure in the real terminal and wait for one key (call while the app is suspended)."""
    try:
        print(f"\nFailed: {message}\nPress any key to return to gitpane...", file=sys.__stdout__, flush=True)
        if sys.platform == "win32":
            import msvcrt

            msvcrt.getwch()
            while msvcrt.kbhit():  # drop the rest of a multi-char key (arrows, F-keys)
                msvcrt.getwch()
        else:
            import termios
            import tty

            fd = sys.__stdin__.fileno()
            old = termios.tcgetattr(fd)
            try:
                tty.setraw(fd)
                os.read(fd, 32)  # one read takes a whole escape sequence
            finally:
                termios.tcsetattr(fd, termios.TCSADRAIN, old)
    except Exception:
        pass  # no terminal to write to or read a key from: don't block


__all__ = [
    "Action",
    "GitError",
    "PROMPT_OFF_ENV",
    "PROMPT_OFF_HINT",
    "Refused",
]
