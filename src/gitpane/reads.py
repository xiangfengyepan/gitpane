"""Read repository state through the `git` CLI (porcelain, NUL-separated)."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

from .gitcli import GitError, git

STAGED_LETTERS = {"A": "A", "M": "M", "D": "D", "R": "R", "C": "A", "T": "M"}


@dataclass(frozen=True)
class FileChange:
    """One `git status` entry. x/y are porcelain v2 XY ('.' = unchanged).

    Untracked files use x == y == '?'; unmerged files use x == '.', y == '!'.
    """

    path: str
    orig: str | None
    x: str
    y: str

    @property
    def staged(self) -> str | None:
        return STAGED_LETTERS.get(self.x)

    @property
    def unstaged(self) -> str | None:
        if self.y == "?":
            return "U"
        if self.y == "!":
            return "C"
        if self.y in ("M", "T"):
            return "M"
        if self.y == "D":
            return "D"
        return None


@dataclass(frozen=True)
class RepoStatus:
    path: Path
    branch: str | None
    head: str | None
    upstream: str | None
    ahead: int
    behind: int
    changes: list[FileChange] = field(default_factory=list)
    upstream_gone: bool = False

    @property
    def detached(self) -> bool:
        return self.branch is None and self.head is not None

    @property
    def unborn(self) -> bool:
        return self.head is None


def read_status(repo: Path) -> RepoStatus:
    out = git(repo, "status", "--porcelain=v2", "--branch", "-z", "--untracked-files=all")
    parts = out.split("\0")
    branch: str | None = None
    head: str | None = None
    upstream: str | None = None
    ahead = behind = 0
    has_ab = False
    changes: list[FileChange] = []
    i = 0
    while i < len(parts):
        line = parts[i]
        i += 1
        if not line:
            continue
        if line.startswith("# branch.oid "):
            oid = line[len("# branch.oid "):]
            head = None if oid == "(initial)" else oid[:7]
        elif line.startswith("# branch.head "):
            name = line[len("# branch.head "):]
            branch = None if name == "(detached)" else name
        elif line.startswith("# branch.upstream "):
            upstream = line[len("# branch.upstream "):]
        elif line.startswith("# branch.ab "):
            a, b = line[len("# branch.ab "):].split()
            ahead, behind = int(a), -int(b)
            has_ab = True
        elif line.startswith("1 "):
            f = line.split(" ", 8)
            changes.append(FileChange(f[8], None, f[1][0], f[1][1]))
        elif line.startswith("2 "):
            f = line.split(" ", 9)
            orig = parts[i]
            i += 1
            changes.append(FileChange(f[9], orig, f[1][0], f[1][1]))
        elif line.startswith("u "):
            f = line.split(" ", 10)
            changes.append(FileChange(f[10], None, ".", "!"))
        elif line.startswith("? "):
            changes.append(FileChange(line[2:], None, "?", "?"))
    return RepoStatus(repo, branch, head, upstream, ahead, behind, changes, upstream is not None and not has_ab)


@dataclass(frozen=True)
class Branch:
    name: str
    remote: bool
    current: bool
    upstream: str | None
    remote_name: str | None = None

    @property
    def short(self) -> str:
        """Branch name without the remote prefix."""
        if self.remote and self.remote_name:
            return self.name[len(self.remote_name) + 1:]
        return self.name


def read_branches(repo: Path) -> list[Branch]:
    remotes = sorted(git(repo, "remote").split(), key=len, reverse=True)
    out = git(
        repo,
        "for-each-ref",
        "--format=%(refname)%1f%(HEAD)%1f%(upstream:short)",
        "refs/heads",
        "refs/remotes",
    )
    local: list[Branch] = []
    remote: list[Branch] = []
    for line in out.split("\n"):  # not splitlines(): ref names may hold U+2028 and the like
        if not line:
            continue
        ref, star, up = line.split("\x1f")
        if ref.startswith("refs/heads/"):
            local.append(Branch(ref[11:], False, star == "*", up or None))
        elif ref.startswith("refs/remotes/"):
            name = ref[13:]
            if name.endswith("/HEAD") or "/" not in name:
                continue
            rname = next((r for r in remotes if name.startswith(r + "/")), name.split("/")[0])
            remote.append(Branch(name, True, False, None, rname))
    return sorted(local, key=lambda b: b.name) + sorted(remote, key=lambda b: b.name)


def read_worktrees(repo: Path) -> dict[str, Path]:
    """Local branch name -> folder of the worktree that has it checked out (this one included)."""
    out = git(repo, "worktree", "list", "--porcelain")
    result: dict[str, Path] = {}
    path: Path | None = None
    for line in out.split("\n"):
        if line.startswith("worktree "):
            path = Path(line[len("worktree "):])
        elif line.startswith("branch refs/heads/") and path is not None and path.is_dir():
            result[line[len("branch refs/heads/"):]] = path.resolve()
    return result


@dataclass(frozen=True)
class Stash:
    ref: str
    message: str


def read_stashes(repo: Path) -> list[Stash]:
    out = git(repo, "stash", "list", "-z", "--format=%gd%x1f%s")
    result = []
    for entry in out.split("\0"):
        if entry:
            ref, msg = entry.split("\x1f", 1)
            result.append(Stash(ref, msg))
    return result


@dataclass(frozen=True)
class FileEntry:
    path: str
    orig: str | None
    code: str
    untracked_stash: bool = False


def _name_status(out: str) -> list[FileEntry]:
    parts = [p for p in out.split("\0")]
    result: list[FileEntry] = []
    i = 0
    while i < len(parts):
        status = parts[i]
        i += 1
        if not status:
            continue
        letter = status[0]
        if letter in ("R", "C"):
            orig, path = parts[i], parts[i + 1]
            i += 2
            result.append(FileEntry(path, orig if letter == "R" else None, "R" if letter == "R" else "A"))
        else:
            path = parts[i]
            i += 1
            result.append(FileEntry(path, None, STAGED_LETTERS.get(letter, letter)))
    return result


def _exists(repo: Path, rev: str) -> bool:
    try:
        git(repo, "rev-parse", "--verify", "-q", rev + "^{commit}")
        return True
    except GitError:
        return False


def read_stash_files(repo: Path, ref: str) -> list[FileEntry]:
    files = _name_status(git(repo, "diff", "--name-status", "-z", "-M", f"{ref}^1", ref))
    # A stash made with -u has a third parent holding the untracked files. Count parents
    # rather than resolving `ref^3`, which git can resolve even when there is no third parent.
    parents = git(repo, "rev-list", "--parents", "-n", "1", ref).split()[1:]
    if len(parents) >= 3:
        out = git(repo, "ls-tree", "-r", "-z", "--name-only", f"{ref}^3")
        files += [FileEntry(p, None, "A", True) for p in out.split("\0") if p]
    return sorted(files, key=lambda f: f.path)


@dataclass(frozen=True)
class Ref:
    name: str
    kind: Literal["head", "local", "remote", "tag"]


@dataclass(frozen=True)
class Commit:
    hash: str
    parents: list[str]
    author: str
    date: str
    subject: str
    refs: list[Ref]


def _refs(decoration: str) -> list[Ref]:
    refs: list[Ref] = []
    for item in filter(None, (d.strip() for d in decoration.split(","))):
        if item.startswith("HEAD -> "):
            target = item[len("HEAD -> "):]
            refs.append(Ref(target.removeprefix("refs/heads/"), "head"))
        elif item == "HEAD":
            refs.append(Ref("HEAD", "head"))
        elif item.startswith("tag: "):
            refs.append(Ref(item[5:].removeprefix("refs/tags/"), "tag"))
        elif item.startswith("refs/heads/"):
            refs.append(Ref(item[11:], "local"))
        elif item.startswith("refs/remotes/"):
            name = item[13:]
            if not name.endswith("/HEAD"):
                refs.append(Ref(name, "remote"))
    return refs


def read_log(repo: Path, skip: int, count: int) -> list[Commit]:
    revs = ["HEAD"] if _exists(repo, "HEAD") else []
    out = git(
        repo,
        "log",
        *revs,
        "--branches",
        "--remotes",
        "--tags",
        "--topo-order",
        "--decorate=full",
        f"--skip={skip}",
        f"--max-count={count}",
        "-z",
        "--format=%H%x1f%P%x1f%an%x1f%ar%x1f%s%x1f%D",
    )
    commits = []
    for entry in out.split("\0"):
        if not entry:
            continue
        h, parents, author, date, subject, deco = entry.split("\x1f", 5)
        commits.append(Commit(h, parents.split(), author, date, subject, _refs(deco)))
    return commits


def read_commit_files(repo: Path, hash: str, parent: str | None) -> list[FileEntry]:
    if parent:
        out = git(repo, "diff", "--name-status", "-z", "-M", parent, hash)
    else:
        out = git(repo, "diff-tree", "--root", "-r", "-z", "--name-status", "-M", "--no-commit-id", hash)
    return _name_status(out)


def read_last_message(repo: Path) -> tuple[str, str]:
    """HEAD's message as (subject, body); the body may span several lines."""
    subject, _, body = git(repo, "log", "-1", "--format=%B").strip("\n").partition("\n")
    return subject.strip(), body.strip("\n")


def read_commit_message(repo: Path, hash: str) -> str:
    return git(
        repo,
        "show",
        "-s",
        "--date=format:%Y-%m-%d %H:%M",
        "--format=commit %H%nAuthor: %an <%ae>%nDate:   %ad%n%n%B",
        hash,
    ).rstrip("\n")
