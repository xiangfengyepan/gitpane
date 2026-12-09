"""The gitpane Textual app: four panels and the git state behind them."""

from __future__ import annotations

import asyncio
import subprocess
import tempfile
from pathlib import Path, PurePosixPath
from typing import Any, Callable

from rich.style import Style
from rich.text import Text
from textual import work
from textual.app import App, ComposeResult, SuspendNotSupported
from textual.binding import Binding
from textual.containers import Horizontal, Vertical
from textual.css.query import NoMatches
from textual.screen import ModalScreen
from textual.widgets import Input, Static
from textual.worker import get_current_worker

from . import actions as A
from . import theme
from .commands import GitpaneCommands
from .diff import Source, load, vimdiff_files
from .gitcli import GitError, git
from .graph import GraphLine, LaneLayout
from .reads import (
    Branch,
    Commit,
    FileChange,
    FileEntry,
    RepoStatus,
    Stash,
    read_branches,
    read_commit_files,
    read_commit_message,
    read_last_message,
    read_log,
    read_stash_files,
    read_stashes,
    read_status,
    read_worktrees,
)
from .widgets.dialogs import ChoiceDialog, ConfirmDialog, InputDialog
from .widgets.panel import Panel
from .widgets.rowlist import Item, RowList
from .widgets.view import DiffView, prepare

PAGE = 200
MIN_WIDTH = 24  # narrowest the left column or [4] may be dragged
MIN_HEIGHT = 3  # a panel keeps its two borders and one row
DEFAULT_SIZES = {"left": "36fr", "view": "64fr", "repo": "1.25fr", "changes": "2.1fr", "graph": "2.4fr"}
EDGE_PANELS = {"v": ("repo", "changes", "graph", "view"), "h1": ("repo", "changes"), "h2": ("changes", "graph")}
COLLAPSED_HEIGHT = 2  # a collapsed panel keeps its top border (with the title) and bottom border
MESSAGE_SECONDS = {False: 5.0, True: 10.0}  # how long a message / an error stays on the bottom line
PANEL_IDS = {1: "repo", 2: "changes", 3: "graph", 4: "view"}
ALT_DIGIT = {1: "inverted_exclamation_mark", 2: "trade_mark_sign", 3: "pound_sign", 4: "cent_sign"}
LOAD_MORE_MARGIN = 20
TABS = ["Status", "Branches", "Stash"]
LAYOUT_TABS = {"side": "Side by side", "inline": "Inline"}

HINTS = {
    "Status": "Choose repo: ↑↓ | Sync: Y | Fetch: f",
    "Branches": "Switch: enter | New branch: n | Delete: d",
    "Stash": "Pop: p | Apply: a | Drop: d",
    "commit-msg": "{mode}: enter | Back: esc",
    "changes": "Stage / unstage: space | Commit: c | Commit & push: C | Amend: a | Stash: s | Discard: d | Discard all: D | {mode}: t",
    "graph": "Expand: enter | Checkout: s | Revert: r | Copy hash: c | Open on web: o | {mode}: t",
    "view": "Side by side / Inline: v | Next / prev change: ] [ | Unchanged: z | Whitespace: i | Wrap: w | Vim: e | Back: esc",
    "modal": "Confirm: enter | Cancel: esc",
    "confirm": "Choose: ←→ | Press: enter | Cancel: esc",
}
PROMPT_WORDS = ("password", "passphrase", "permission denied", "terminal prompts", "authentication", "could not read")


def _split(path: str) -> tuple[str, str]:
    p = PurePosixPath(path)
    parent = str(p.parent)
    return p.name, "" if parent == "." else parent


def _letter(code: str | None) -> Text:
    code = code or "?"
    return Text(code, style=Style(color=theme.LETTER_COLOURS.get(code, theme.YELLOW)))


def _lanes(line: GraphLine) -> Text:
    t = Text()
    for ch, lane in zip(line.text, line.lanes):
        colour = theme.LANE_COLOURS[lane % len(theme.LANE_COLOURS)] if lane >= 0 else theme.GRAY
        t.append(ch, style=Style(color=colour))
    return t


def tree_rows(paths: list[str], folded: Callable[[str], bool]) -> list[tuple[str, int, str, str]]:
    """("dir" | "file", depth, path, label) for each row of a file tree, folders first.
    A folder whose only content is one folder shares its row (VS Code's compact folders:
    `src/gitpane`); the rows inside a folded folder are left out."""
    root: dict[str, Any] = {}
    for p in paths:
        node = root
        *dirs, name = p.split("/")
        for d in dirs:
            node = node.setdefault(d + "/", {})  # the "/" keeps a folder apart from a file of the same name
        node[name] = None
    out: list[tuple[str, int, str, str]] = []

    def walk(node: dict[str, Any], depth: int, prefix: str) -> None:
        for key in sorted(k for k in node if k.endswith("/")):
            child, label = node[key], key[:-1]
            while len(child) == 1 and next(iter(child)).endswith("/"):
                (only, child), = child.items()
                label += "/" + only[:-1]
            path = prefix + label
            out.append(("dir", depth, path, label))
            if not folded(path):
                walk(child, depth + 1, path + "/")
        for key in sorted(k for k in node if not k.endswith("/")):
            out.append(("file", depth, prefix + key, key))

    walk(root, 0, "")
    return out


def _dir_left(depth: int, label: str, folded: bool) -> Text:
    return Text("  " * depth) + Text(f"{'▸' if folded else '▾'} {label}", style=Style(color=theme.BLUE))


class RepoPanel(Panel):
    BINDINGS = [
        Binding("left", "app.tab(-1)", show=False),
        Binding("right", "app.tab(1)", show=False),
        Binding("Y", "app.sync", show=False),
        Binding("f", "app.fetch", show=False),
        Binding("enter", "app.switch_branch", show=False),
        Binding("n", "app.new_branch", show=False),
        Binding("d", "app.repo_delete", show=False),
        Binding("p", "app.pop", show=False),
        Binding("a", "app.apply_stash", show=False),
    ]


COMMIT_MODES = {"commit": "Commit", "push": "Commit & push", "amend": "Amend last commit"}


class CommitInput(Input):
    """The commit message box at the top of [2]; enter does what c, C or a chose."""

    BINDINGS = [
        Binding("escape,down", "app.focus_changes", show=False),
    ]


class ChangesPanel(Panel):
    BINDINGS = [
        Binding("space", "app.stage_toggle", show=False),
        Binding("c", "app.commit_box('commit')", show=False),
        Binding("C", "app.commit_box('push')", show=False),
        Binding("a", "app.commit_box('amend')", show=False),
        Binding("s", "app.stash", show=False),
        Binding("d", "app.discard", show=False),
        Binding("D", "app.discard_all", show=False),
        Binding("t", "app.toggle_changes_tree", show=False),
        Binding("enter", "app.fold_change_dir", show=False),
    ]


class GraphPanel(Panel):
    BINDINGS = [
        Binding("enter", "app.expand", show=False),
        Binding("s", "app.checkout_commit", show=False),
        Binding("r", "app.revert", show=False),
        Binding("c", "app.copy_hash", show=False),
        Binding("o", "app.open_commit", show=False),
        Binding("t", "app.toggle_tree", show=False),
    ]


class GitpaneApp(App[None]):
    CSS_PATH = "gitpane.tcss"
    TITLE = "gitpane"
    COMMANDS = {GitpaneCommands}  # only gitpane's own: no theme switching or screenshots
    BINDINGS = [
        Binding("1", "focus_panel(1)", show=False),
        Binding("2", "focus_panel(2)", show=False),
        Binding("3", "focus_panel(3)", show=False),
        Binding("4", "focus_panel(4)", show=False),
        # Few terminals send ctrl+digit; f1-f4 always work. Alt+digit arrives as esc + digit, which
        # Textual reads as the character macOS's Option+digit types (¡ ™ £ ¢), so both names are bound.
        *(Binding(f"alt+{n},{ALT_DIGIT[n]},ctrl+{n},f{n}", f"collapse_panel({n})", show=False) for n in range(1, 5)),
        Binding("q", "quit_panel", show=False),
        Binding("slash", "search", show=False),
        Binding("colon", "command", show=False),
        Binding("R", "refresh", show=False),
    ]

    def __init__(self, repos: list[Path]) -> None:
        super().__init__()
        self.repos = repos
        self.active: Path = repos[0]
        self.statuses: dict[Path, RepoStatus | None] = {}
        self.branches: list[Branch] = []
        self.worktrees: dict[str, Path] = {}  # local branch -> the worktree folder that has it
        self.stashes: list[Stash] = []
        self.stash_files: dict[str, list[FileEntry]] = {}
        self.commits: list[Commit] = []
        self.graph_more = False
        self.lanes = LaneLayout()
        self.graph_line: dict[str, GraphLine] = {}
        self.graph_after: dict[str, GraphLine] = {}
        self.expanded: set[str] = set()
        self.folded: set[str] = set()  # "<hash>:<dir>" folders folded in the graph's tree view
        self.commit_files: dict[str, list[FileEntry]] = {}
        self.tree_mode = False
        self.changes_tree = False
        self.changes_folded: set[str] = set()  # "<group>:<dir>" folders folded in [2]'s tree view
        self.commit_mode = "commit"  # what enter in the commit box does: commit, push or amend
        self.amend_from: tuple[str, str] | None = None  # (subject, body) of the commit being amended
        self.tab = "Status"
        self.owner = "changes"  # the list [4] follows
        self.back_to = "changes-list"
        self.loaded_once = False
        self.keys_text = ""
        self.message_text = ""
        self.view_gen = 0  # bumped whenever [4] is asked to show something new
        self._start: dict[str, int] = {}
        self.collapsed: set[str] = set()
        self.source: Source | None = None  # the file diff [4] shows, if any
        self.search_text = ""
        self.last_command = ""
        self.command_output = False  # [4] shows the output of a `:` command
        self._message_timer: Any = None

    # ------------------------------------------------------------------ layout
    def compose(self) -> ComposeResult:
        with Horizontal(id="main"):
            with Vertical(id="left"):
                with RepoPanel(1, id="repo"):
                    yield RowList(id="repo-list")
                with ChangesPanel(2, id="changes"):
                    yield CommitInput(placeholder=self._placeholder(), id="commit-msg", compact=True)
                    yield RowList(id="changes-list")
                with GraphPanel(3, id="graph"):
                    yield RowList(id="graph-list")
            with Panel(4, id="view"):
                yield DiffView(id="diff")
        with Horizontal(id="bottom"):
            yield Static("", id="keys")
            yield Static("", id="message")

    def on_mount(self) -> None:
        self.update_titles()
        self.query_one("#changes-list", RowList).focus()
        self.reload()

    # ----------------------------------------------------------- small helpers
    def rows(self, name: str) -> RowList:
        return self.query_one(f"#{name}-list", RowList)

    @property
    def view(self) -> DiffView:
        return self.query_one("#diff", DiffView)

    @property
    def status(self) -> RepoStatus | None:
        return self.statuses.get(self.active)

    def name_of(self, repo: Path) -> str:
        return repo.name or str(repo)

    def say(self, text: str, error: bool = False) -> None:
        self.message_text = text
        msg = self.query_one("#message", Static)
        msg.update(Text(text))
        msg.set_class(error, "error")
        if self._message_timer is not None:
            self._message_timer.stop()
        self._message_timer = self.set_timer(MESSAGE_SECONDS[error], lambda: self.say("") if text else None)

    def update_titles(self) -> None:
        self.query_one("#repo", Panel).set_title(TABS, self.tab)
        stash = self.selected_stash() if self.tab == "Stash" else None
        mode = "tree" if self.changes_tree else "list"
        self.query_one("#changes", Panel).set_title(["Changes"], "Changes", f"{mode} ─ {stash.ref}" if stash else mode)
        self.query_one("#graph", Panel).set_title(["Graph"], "Graph", "tree" if self.tree_mode else "list")
        view = self.view
        layout = view.layout_mode or ("side" if self.size.width >= 120 else "inline")
        self.query_one("#view", Panel).set_title(list(LAYOUT_TABS.values()), LAYOUT_TABS[layout], view.title)

    def update_keys(self) -> None:
        focused = self.focused
        fid = focused.id if focused is not None else None
        if isinstance(self.screen, ModalScreen):
            hint = HINTS["confirm" if isinstance(self.screen, (ConfirmDialog, ChoiceDialog)) else "modal"]
        elif fid == "commit-msg":
            hint = HINTS["commit-msg"].format(mode=COMMIT_MODES[self.commit_mode])
        elif fid == "repo-list":
            hint = HINTS[self.tab]
        elif fid == "changes-list":
            hint = HINTS["changes"].format(mode="List view" if self.changes_tree else "Tree view")
        elif fid == "graph-list":
            hint = HINTS["graph"].format(mode="List view" if self.tree_mode else "Tree view")
        elif fid == "diff":
            lines = self.view.line_range()
            hint = HINTS["view"] + (f" | {lines}" if lines else "")
        else:
            hint = ""
        self.keys_text = hint
        self.query_one("#keys", Static).update(Text(hint))

    # ------------------------------------------------------------------ reload
    @staticmethod
    def _read_status(repo: Path) -> RepoStatus | None:
        try:
            return read_status(repo)
        except (GitError, OSError):
            return None

    @work(thread=True, exclusive=True, group="reload")
    def reload(self) -> None:
        """Read the active repo first and show it, then refresh the other repos' rows."""
        worker = get_current_worker()
        active = self.active
        statuses = dict(self.statuses)
        snap: dict[str, Any] = {}
        try:
            statuses[active] = read_status(active)
        except (GitError, OSError) as e:
            statuses[active] = None
            snap["status_error"] = f"Couldn't read the status: {getattr(e, 'message', e)}"
        try:
            count = max(PAGE, len(self.commits)) if self.loaded_once else PAGE
            snap["branches"] = read_branches(active)
            snap["worktrees"] = read_worktrees(active)
            snap["stashes"] = read_stashes(active)
            snap["commits"] = read_log(active, 0, count)
            snap["count"] = count
        except (GitError, OSError) as e:
            snap["error"] = getattr(e, "message", str(e))
        if worker.is_cancelled:
            return
        self.call_from_thread(self._apply, active, statuses, snap)
        others = {repo: self._read_status(repo) for repo in self.repos if repo != active}
        if not worker.is_cancelled:
            self.call_from_thread(self._apply_others, others)

    def _apply_others(self, others: dict[Path, RepoStatus | None]) -> None:
        self.statuses.update(others)
        if self.tab == "Status":
            self.rebuild_repo()

    def _apply(self, active: Path, statuses: dict[Path, RepoStatus | None], snap: dict[str, Any]) -> None:
        if active != self.active:
            return  # a newer reload for the repo now selected is on its way
        self.statuses = statuses
        if "status_error" in snap:
            self.say(snap["status_error"], error=True)
        if "error" in snap:
            self.say(snap["error"], error=True)
            self.branches, self.stashes, commits = [], [], []
            self.worktrees = {}
            self.graph_more = False
        else:
            self.branches = snap["branches"]
            self.worktrees = snap["worktrees"]
            self.stashes = snap["stashes"]
            commits = snap["commits"]
            self.graph_more = len(commits) >= snap["count"]
        self.stash_files = {}
        self.commit_files = {k: v for k, v in self.commit_files.items() if k in self.expanded}
        self._layout_graph(commits)
        self.loaded_once = True
        self.rebuild_all()

    def _layout_graph(self, commits: list[Commit]) -> None:
        self.commits = []
        self.lanes = LaneLayout()
        self.graph_line, self.graph_after = {}, {}
        for c in commits:
            self._lay_one(c)

    def _lay_one(self, c: Commit) -> None:
        self.commits.append(c)
        self.graph_line[c.hash] = self.lanes.next(c.hash, c.parents)
        self.graph_after[c.hash] = self.lanes.passing()

    def load_more(self) -> None:
        if not self.graph_more:
            return
        try:
            more = read_log(self.active, len(self.commits), PAGE)
        except GitError as e:
            self.say(e.message, error=True)
            return
        self.graph_more = len(more) >= PAGE
        for c in more:
            self._lay_one(c)
        self.rebuild_graph()

    # ------------------------------------------------------------- row builders
    def rebuild_all(self) -> None:
        self.rebuild_repo()
        self.rebuild_changes()
        self.rebuild_graph()
        self.update_titles()
        self.update_keys()
        self.update_view()

    def _sync_mark(self, st: RepoStatus | None) -> Text:
        if st is None:
            return Text("!", style=Style(color=theme.RED))
        if st.upstream is None:
            return Text("·", style=Style(color=theme.GRAY))
        if st.upstream_gone:
            return Text("✗", style=Style(color=theme.RED))
        if st.ahead or st.behind:
            parts = ([f"↑{st.ahead}"] if st.ahead else []) + ([f"↓{st.behind}"] if st.behind else [])
            return Text(" ".join(parts), style=Style(color=theme.YELLOW))
        return Text("✓", style=Style(color=theme.GREEN))

    def head_label(self, st: RepoStatus | None) -> str:
        if st is None:
            return "unreadable"
        if st.detached:
            return f"(detached) {st.head}"
        if st.unborn:
            return f"{st.branch} (no commits)"
        return st.branch or "?"

    def rebuild_repo(self) -> None:
        rl = self.rows("repo")
        items: list[Item] = []
        keep: str | None = None
        empty = ""
        gray = Style(color=theme.GRAY)
        if self.tab == "Status":
            for repo in self.repos:
                st = self.statuses.get(repo)
                left = Text.assemble(
                    self._sync_mark(st), " ", (self.name_of(repo), "bold"), " → ",
                    (self.head_label(st), Style(color=theme.GREEN)),
                )
                n = len(st.changes) if st else 0
                items.append(Item(str(repo), left, Text(f"{n} changed" if n else "", style=gray), repo))
            keep = str(self.active)
        elif self.tab == "Branches":
            st = self.status
            for b in self.branches:
                cur = b.current and st is not None and not st.detached
                colour = theme.RED if b.remote else theme.GREEN if cur else theme.FG
                left = Text.assemble(("* " if cur else "  ", Style(color=theme.GREEN)), (b.name, Style(color=colour)))
                if b.remote:
                    right = "remote"
                elif cur:
                    if st and st.upstream_gone:
                        right = "upstream gone"
                    else:
                        right = "✓" if st and st.upstream and not (st.ahead or st.behind) else ""
                elif b.name in self.worktrees:
                    right = "worktree"
                else:
                    right = "" if b.upstream else "local only"
                items.append(Item(f"b:{b.remote}:{b.name}", left, Text(right, style=gray), b))
            empty = "No branches yet."
        else:
            for s in self.stashes:
                items.append(Item(f"s:{s.ref}", Text.assemble((s.ref, gray), " ", s.message), Text(), s))
            empty = f"No stashes in {self.name_of(self.active)}."
        rl.set_items(items, keep=keep, empty=empty)

    def _file_item(self, id: str, path: str, orig: str | None, code: str | None, data: Any) -> Item:
        name, folder = _split(path)
        left = Text.assemble(name, " ", (folder, Style(color=theme.GRAY)))
        if orig:
            left.append(f" ← {orig}", style=Style(color=theme.GRAY))
        return Item(id, left, _letter(code), data)

    def _file_rows(self, group: str, files: list[tuple[str, str | None, str | None, Any]]) -> list[Item]:
        """The rows of one group of [2] (S, U or a stash): a flat list, or a tree in tree view.
        Each file is (path, original path of a rename, status letter, row data)."""
        if not self.changes_tree:
            return [self._file_item(f"{group}:{p}", p, orig, code, data) for p, orig, code, data in files]
        by_path = {f[0]: f for f in files}
        items: list[Item] = []
        for kind, depth, path, label in tree_rows(list(by_path), lambda d: f"{group}:{d}" in self.changes_folded):
            if kind == "dir":
                left = _dir_left(depth, label, f"{group}:{path}" in self.changes_folded)
                items.append(Item(f"d{group}:{path}", left, Text(), ("dir", group, path)))
                continue
            _, orig, code, data = by_path[path]
            left = Text("  " * depth + label)
            if orig:
                left.append(f" ← {orig}", style=Style(color=theme.GRAY))
            items.append(Item(f"{group}:{path}", left, _letter(code), data))
        return items

    def rebuild_changes(self) -> None:
        rl = self.rows("changes")
        name = self.name_of(self.active)
        items: list[Item] = []
        header = Style(color=theme.GRAY, bold=True)
        gray = Style(color=theme.GRAY)
        if self.tab == "Stash":
            stash = self.selected_stash()
            if stash is None:
                rl.set_items([], empty=f"No stashes in {name}.")
                return
            items.append(Item("hdr:stash", Text(f"Stash · {stash.message}", style=header), Text(), None, False))
            files = self.files_of_stash(stash)
            items += self._file_rows(f"st:{stash.ref}", [(f.path, f.orig, f.code, ("stash", stash, f)) for f in files])
            rl.set_items(items)
            return
        st = self.status
        changes = sorted(st.changes, key=lambda c: c.path) if st else []
        staged = [c for c in changes if c.staged]
        unstaged = [c for c in changes if c.unstaged]
        if staged:
            items.append(Item("hdr:S", Text("Staged Changes", style=header), Text(str(len(staged)), style=gray), ("group", "S")))
            items += self._file_rows("S", [(c.path, c.orig, c.staged, ("S", c)) for c in staged])
        if unstaged:
            items.append(Item("hdr:U", Text("Changes", style=header), Text(str(len(unstaged)), style=gray), ("group", "U")))
            items += self._file_rows("U", [(c.path, None, c.unstaged, ("U", c)) for c in unstaged])
        keep = None
        cur = rl.current
        if cur is None or cur.id.startswith("st:") or cur.id == "hdr:stash":
            keep = next((it.id for it in items if not it.id.startswith("hdr:")), None)
        empty = f"No changes in {name}. Working tree clean." if self.status else f"Couldn't read the status of {name}."
        rl.set_items(items, keep=keep, empty=empty)

    def _commit_row(self, c: Commit) -> Item:
        left = _lanes(self.graph_line[c.hash])
        left.append(" ")
        left.append("▾" if c.hash in self.expanded else "▸", style=Style(color=theme.GRAY))
        colours = {"head": theme.CYAN, "local": theme.GREEN, "remote": theme.RED, "tag": theme.YELLOW}
        for ref in c.refs:  # badges before the subject so a narrow panel never hides them
            label = ref.name if ref.kind != "head" or ref.name == "HEAD" else f"HEAD → {ref.name}"
            left.append(" ")
            left.append(f"[{label}]", style=Style(color=colours[ref.kind]))
        left.append(" ")
        left.append(c.subject)
        return Item(f"c:{c.hash}", left, Text(c.date, style=Style(color=theme.GRAY)), ("commit", c))

    def rebuild_graph(self) -> None:
        rl = self.rows("graph")
        items: list[Item] = []
        gray = Style(color=theme.GRAY)
        for c in self.commits:
            items.append(self._commit_row(c))
            if c.hash not in self.expanded:
                continue
            after = self.graph_after[c.hash]
            pad = " " * max(0, len(self.graph_line[c.hash].text) - len(after.text))
            files = self.commit_files.get(c.hash, [])
            if not self.tree_mode:
                for f in files:
                    name, folder = _split(f.path)
                    left = _lanes(after) + Text(pad + "   ") + Text.assemble(name, " ", (folder, gray))
                    items.append(Item(f"f:{c.hash}:{f.path}", left, _letter(f.code), ("file", c, f)))
                continue
            by_path = {f.path: f for f in files}
            for kind, depth, path, label in tree_rows(list(by_path), lambda d: f"{c.hash}:{d}" in self.folded):
                lead = _lanes(after) + Text(pad + "   ")
                if kind == "dir":
                    left = lead + _dir_left(depth, label, f"{c.hash}:{path}" in self.folded)
                    items.append(Item(f"d:{c.hash}:{path}", left, Text(), ("dir", c, path)))
                else:
                    f = by_path[path]
                    items.append(Item(f"f:{c.hash}:{path}", lead + Text("  " * depth + label), _letter(f.code), ("file", c, f)))
        rl.set_items(items, empty="No commits yet.")

    # -------------------------------------------------------------- selection
    def selected_stash(self) -> Stash | None:
        if not self.stashes or not self.is_mounted:
            return None
        item = self.rows("repo").current
        if self.tab == "Stash" and item and isinstance(item.data, Stash):
            return item.data
        return self.stashes[0]

    def files_of_stash(self, stash: Stash) -> list[FileEntry]:
        if stash.ref not in self.stash_files:
            try:
                self.stash_files[stash.ref] = read_stash_files(self.active, stash.ref)
            except GitError as e:
                self.say(e.message, error=True)
                self.stash_files[stash.ref] = []
        return self.stash_files[stash.ref]

    def on_row_list_highlighted(self, event: RowList.Highlighted) -> None:
        rl = event.rowlist
        if rl.id == "repo-list":
            item = event.item
            if self.tab == "Status" and item and item.data != self.active:
                self.switch_repo(item.data)
                return
            if self.tab == "Stash":
                self.rebuild_changes()
                self.update_titles()
        elif rl.id == "graph-list" and self.graph_more and rl.cursor >= len(rl.items) - LOAD_MORE_MARGIN:
            self.load_more()
        if rl.id == f"{self.owner}-list" or (rl.id == "repo-list" and self.owner == "changes"):
            self.update_view()

    def switch_repo(self, repo: Path) -> None:
        """Make `repo` active. The old repo's branches, stashes and commits are dropped at
        once, so no key can act on them while the new repo loads."""
        self.active = repo
        self.branches, self.stashes, self.stash_files = [], [], {}
        self.expanded.clear()
        self.folded.clear()
        self.changes_folded.clear()
        self.commit_files.clear()
        self._layout_graph([])
        self.graph_more = False
        self.loaded_once = False
        self.say(f"Opened {self.name_of(repo)}")
        self.rebuild_changes()
        self.rebuild_graph()
        self.update_view()
        self.reload()

    def on_row_list_clicked(self, event: RowList.Clicked) -> None:
        data = event.item.data
        if event.rowlist.id == "graph-list" and isinstance(data, tuple) and data[0] in ("commit", "dir"):
            self.action_expand()
        elif event.rowlist.id == "changes-list" and isinstance(data, tuple) and data[0] == "dir":
            self.action_fold_change_dir()

    def on_row_list_scrolled(self, event: RowList.Scrolled) -> None:
        rl = event.rowlist
        if rl.id != "graph-list" or not self.graph_more:
            return
        bottom = int(rl.scroll_offset.y) + rl.scrollable_content_region.height
        if bottom >= len(rl.items) - LOAD_MORE_MARGIN:
            self.call_later(self.load_more)

    def on_diff_view_moved(self, event: DiffView.Moved) -> None:
        if self.focused is self.view:
            self.update_keys()

    def on_descendant_focus(self, event: Any) -> None:
        widget = event.widget
        if isinstance(widget, RowList) and widget.id:
            self.owner = widget.id.removesuffix("-list")
            self.back_to = widget.id
            self.update_view()
        self.update_keys()

    def on_diff_view_back(self, event: DiffView.Back) -> None:
        self.query_one(f"#{self.back_to}", RowList).focus()

    def on_diff_view_layout_changed(self, event: DiffView.LayoutChanged) -> None:
        self.update_titles()

    def on_panel_tab_clicked(self, event: Panel.TabClicked) -> None:
        if event.panel.id == "repo":
            self.set_tab(event.tab)
            self.rows("repo").focus()
        elif event.panel.id == "view":
            self.view.set_layout("side" if event.tab == LAYOUT_TABS["side"] else "inline")

    # --------------------------------------------------------------- resizing
    def edge_at(self, panel: Panel, x: int, y: int) -> str | None:
        """Which draggable border (x, y) inside `panel` sits on: "v" between the left column
        and [4], "h1" between [1] and [2], "h2" between [2] and [3]; None elsewhere."""
        w, h = panel.outer_size
        pid = panel.id
        if (pid in ("repo", "changes", "graph") and x == w - 1) or (pid == "view" and x == 0):
            return "v"
        if (pid == "repo" and y == h - 1) or (pid == "changes" and y == 0):
            return "h1"
        if (pid == "changes" and y == h - 1) or (pid == "graph" and y == 0):
            return "h2"
        return None

    def hover_edge(self, edge: str | None) -> None:
        lit = set(EDGE_PANELS.get(edge, ())) if edge else set()
        for pid in ("repo", "changes", "graph", "view"):
            self.query_one(f"#{pid}", Panel).set_class(pid in lit, "resizing")

    def resize_begin(self, edge: str) -> None:
        self._start = {pid: self.query_one(f"#{pid}").outer_size.height for pid in ("repo", "changes")}
        self.hover_edge(edge)

    def resize_to(self, edge: str, sx: int, sy: int) -> None:
        if edge == "v":
            width = max(MIN_WIDTH, min(sx + 1, self.size.width - MIN_WIDTH))
            self.query_one("#left").styles.width = width
            self.query_one("#view").styles.width = "1fr"
            return
        repo, changes, graph = (self.query_one(f"#{p}") for p in ("repo", "changes", "graph"))
        left_h = self.query_one("#left").size.height
        if edge == "h1":  # [2]'s bottom border stays put
            both = self._start["repo"] + self._start["changes"]
            repo_h = max(MIN_HEIGHT, min(sy - repo.region.y + 1, both - MIN_HEIGHT))
            changes_h = both - repo_h
        else:
            repo_h = repo.outer_size.height
            changes_h = max(MIN_HEIGHT, min(sy - changes.region.y + 1, left_h - repo_h - MIN_HEIGHT))
        repo.styles.height = repo_h
        changes.styles.height = changes_h
        graph.styles.height = "1fr"

    def resize_end(self) -> None:
        self.hover_edge(None)

    def reset_sizes(self) -> None:
        for wid, size in DEFAULT_SIZES.items():
            node = self.query_one(f"#{wid}")
            if wid in ("left", "view"):
                node.styles.width = size
            else:
                node.styles.height = COLLAPSED_HEIGHT if wid in self.collapsed else size
        # [4] collapses sideways: hidden, so the left column takes the whole width.
        self.query_one("#view").display = "view" not in self.collapsed

    def on_resize(self, event: Any) -> None:
        """Keep dragged sizes inside a smaller terminal."""
        if not self.is_mounted:
            return
        left = self.query_one("#left")
        w = left.styles.width
        if w is not None and w.unit.name == "CELLS" and w.value > self.size.width - MIN_WIDTH:
            left.styles.width = max(MIN_WIDTH, self.size.width - MIN_WIDTH)
        repo, changes = self.query_one("#repo"), self.query_one("#changes")
        rh, ch = repo.styles.height, changes.styles.height
        if rh is not None and ch is not None and rh.unit.name == "CELLS" and ch.unit.name == "CELLS":
            room = self.size.height - 1 - MIN_HEIGHT  # bottom line and [3]
            if rh.value + ch.value > room:
                self.reset_sizes()

    # ------------------------------------------------------------------ view
    def update_view(self) -> None:
        if self.command_output:
            if self.view.has_focus:
                return  # keep a command's output (a reload must not replace it) until [4] is left
            self.command_output = False
        self.view_gen += 1
        self.source = None
        view = self.view
        item = self.rows(self.owner).current
        data = item.data if item else None
        kind = data[0] if isinstance(data, tuple) else None
        if self.owner == "changes" and kind in ("S", "U"):
            c: FileChange = data[1]
            self.show_source(Source("staged", c.path, c.orig) if kind == "S" else Source("unstaged", c.path))
        elif self.owner == "changes" and kind == "stash":
            _, stash, f = data
            if f.untracked_stash:
                self.show_source(Source("stash", f.path, None, None, f"{stash.ref}^3"))
            else:
                self.show_source(Source("stash", f.path, f.orig, f"{stash.ref}^1", stash.ref))
        elif self.owner == "graph" and kind == "commit":
            c = data[1]
            try:
                text = read_commit_message(self.active, c.hash)
            except GitError as e:
                text = e.message
            n = len(self.commit_files[c.hash]) if c.hash in self.commit_files else None
            files = f"{n} file{'s' if n != 1 else ''} changed · " if n is not None else ""
            view.show_text(c.hash[:7], f"{text}\n\n{files}enter to {'fold' if c.hash in self.expanded else 'expand'}")
        elif self.owner == "graph" and kind == "file":
            _, c, f = data
            self.show_source(Source("commit", f.path, f.orig, c.parents[0] if c.parents else None, c.hash))
        else:
            hint = {"changes": "Select a file to see its changes.", "graph": "Select a commit or one of its files."}
            view.clear(hint.get(self.owner, ""))
        self.update_titles()

    def show_source(self, src: Source) -> None:
        self.source = src
        self._load_source(src, self.active, self.view_gen, self.view.ignore_ws)

    @work(thread=True, exclusive=True, group="view")
    def _load_source(self, src: Source, repo: Path, gen: int, ignore_ws: bool) -> None:
        # No widget lookups in here: the thread may still run while the app shuts down.
        worker = get_current_worker()
        loaded = load(repo, src)
        prep = prepare(loaded, src.path, ignore_ws)
        title = f"{src.orig} → {src.path}" if src.orig and src.orig != src.path else src.path
        if not worker.is_cancelled:
            self.call_from_thread(self._show_loaded, title, loaded, prep, src.path, gen)

    def _show_loaded(self, title: str, loaded: Any, prep: Any, path: str, gen: int) -> None:
        if gen != self.view_gen:
            return  # [4] has moved on to something else since this was requested
        try:
            view = self.view
        except NoMatches:
            return  # the app is closing: its widgets are already gone
        view.show_diff(title, loaded, prep, path)
        self.update_titles()

    # --------------------------------------------------------------- dialogs
    async def confirm(self, title: str, body: str, ok: str = "Confirm", danger: bool = False) -> bool:
        self.call_after_refresh(self.update_keys)
        result = await self.push_screen_wait(ConfirmDialog(title, body, ok, danger))
        self.update_keys()
        return bool(result)

    async def ask(self, title: str, placeholder: str, ok: str = "OK", value: str = "") -> str | None:
        self.call_after_refresh(self.update_keys)
        result = await self.push_screen_wait(InputDialog(title, placeholder, ok, value))
        self.update_keys()
        return result

    # --------------------------------------------------------------- running
    async def run_actions(self, actions: list[A.Action], done: str) -> bool:
        """Run git; True if every command succeeded."""
        repo = self.active
        try:
            if any(a.prompts for a in actions):
                last = await self._run_prompting(repo, actions)
                self.say(last or done)
            else:
                await asyncio.to_thread(A.run_quiet, repo, actions)
                self.say(done)
            return True
        except GitError as e:
            self.say(e.message, error=True)
            return False
        finally:
            self.reload()

    async def _run_prompting(self, repo: Path, actions: list[A.Action]) -> str:
        try:
            last = ""
            error: Exception | None = None
            with self.suspend():
                # Never raise out of suspend(): Textual skips resuming the app when its block raises.
                try:
                    for action in actions:
                        code, last = A.run_in_terminal(repo, action)
                        if code != 0:
                            raise GitError(last or f"git {' '.join(action.args)} failed")
                except (Exception, KeyboardInterrupt) as e:
                    error = e if isinstance(e, Exception) else GitError("Interrupted")
                    A.wait_key(getattr(error, "message", "") or str(error) or type(error).__name__)
            if error:
                raise error
            return last
        except SuspendNotSupported:
            try:
                return await asyncio.to_thread(A.run_quiet, repo, actions, A.PROMPT_OFF_ENV)
            except GitError as e:
                if any(w in e.message.lower() for w in PROMPT_WORDS):
                    raise GitError(f"{e.message} — {A.PROMPT_OFF_HINT}") from e
                raise

    def start(self, coro: Any) -> None:
        self.run_worker(coro, group="flow")

    # ---------------------------------------------------------- app actions
    def check_action(self, action: str, parameters: tuple[object, ...]) -> bool | None:
        if isinstance(self.screen, ModalScreen) and action in ("focus_panel", "quit_panel", "collapse_panel", "search", "command"):
            return False
        return True

    def action_focus_panel(self, n: int) -> None:
        self.query_one({1: "#repo-list", 2: "#changes-list", 3: "#graph-list", 4: "#diff"}[n]).focus()

    def action_collapse_panel(self, n: int) -> None:
        pid = PANEL_IDS[n]
        self.collapsed ^= {pid}
        self.reset_sizes()  # shortcut: dragged sizes go back to the defaults; keep them if that annoys
        if pid == "view" and pid in self.collapsed and self.view.has_focus:
            self.query_one(f"#{self.back_to}", RowList).focus()

    def action_search(self) -> None:
        target = self.focused
        if isinstance(target, (RowList, DiffView)):
            self.start(self._search(target))

    async def _search(self, target: RowList | DiffView) -> None:
        # Opens with the last search filled in, so `/` then enter finds the next match.
        query = await self.ask("Search", "Text to find", "Find", self.search_text)
        target.focus()
        if not query:
            return
        self.search_text = query
        if target.find(query):
            self.say(f"Found: {query}")
        else:
            self.say(f"No match for: {query}", error=True)

    def action_refresh(self) -> None:
        # Re-read everything from git, e.g. after editing .gitignore or .git/info/exclude outside.
        self.stash_files.clear()
        self.reload()
        self.update_view()
        self.say(f"Refreshed {self.name_of(self.active)}")

    def action_command(self) -> None:
        self.start(self._command())

    async def _command(self) -> None:
        repo = self.active
        command = await self.ask(f"Run in {self.name_of(repo)}", "A command, e.g. git log --oneline -20", "Run", self.last_command)
        if not command:
            return
        self.last_command = command
        self.say(f"Running: {command}")
        code, out = await asyncio.to_thread(A.run_shell, repo, command)
        status = f"timed out after {A.SHELL_TIMEOUT} s" if code is None else f"exit code {code}"
        self.view_gen += 1  # a diff still loading must not replace the output
        self.source = None
        self.command_output = True
        self.view.show_text(f"$ {command}", f"{out.rstrip()}\n\n[{status}]")
        self.view.focus()
        self.update_titles()
        self.say(f"{command}: {status}", error=code != 0)
        self.reload()  # the command may have changed the repo

    def action_quit_panel(self) -> None:
        self.exit()

    def action_help_quit(self) -> None:
        # Textual binds ctrl+c here; it must not quit (people press it to copy or to stop git).
        self.say("To quit, press q")

    def set_tab(self, tab: str) -> None:
        if tab == self.tab:
            return
        self.tab = tab
        self.rebuild_repo()
        self.rebuild_changes()
        self.update_keys()
        self.update_view()

    def action_tab(self, step: int) -> None:
        self.set_tab(TABS[(TABS.index(self.tab) + step) % len(TABS)])

    # [1] Repository
    # `anywhere`: run from the command palette, whatever [1] shows (the keys only act in their tab).
    def action_sync(self, anywhere: bool = False) -> None:
        st = self.status
        if (self.tab != "Status" and not anywhere) or st is None:
            return
        try:
            acts = A.sync(st)
        except A.Refused as e:
            self.say(e.message, error=True)
            return
        self.start(self.run_actions(acts, f"Synced {self.name_of(self.active)}"))

    def action_fetch(self, anywhere: bool = False) -> None:
        if self.tab == "Status" or anywhere:
            self.start(self.run_actions(A.fetch(), f"Fetched {self.name_of(self.active)}"))

    def _branch(self) -> Branch | None:
        item = self.rows("repo").current
        return item.data if self.tab == "Branches" and item and isinstance(item.data, Branch) else None

    def action_switch_branch(self) -> None:
        b = self._branch()
        if b is None:
            return
        st = self.status
        if not b.remote and b.current and st and not st.detached:
            self.say(f"Already on {b.name}")
            return
        locals_ = {x.name for x in self.branches if not x.remote}
        local = b.short if b.remote else b.name
        if not (b.current and not b.remote) and local in self.worktrees:
            # git refuses to check a branch out twice: open the worktree that has it instead.
            self.open_worktree(self.worktrees[local])
            return
        self.start(self.run_actions(A.switch(b, locals_), f"Switched to {b.short}"))

    def open_worktree(self, path: Path) -> None:
        repo = next((r for r in self.repos if r.resolve() == path), None)
        if repo is None:
            repo = path
            self.repos.append(repo)
        self.switch_repo(repo)  # before set_tab: its list rebuild must already keep the new repo selected
        self.set_tab("Status")
        self.rebuild_repo()
        self.say(f"$ cd {repo}")

    def action_new_branch(self, anywhere: bool = False) -> None:
        if self.tab != "Branches" and not anywhere:
            return

        async def flow() -> None:
            name = await self.ask("New branch", "Branch name (from HEAD)", "Create")
            if name:
                await self.run_actions(A.create_branch(name), f"Switched to new branch {name}")

        self.start(flow())

    def action_repo_delete(self) -> None:
        if self.tab == "Branches":
            self._delete_branch()
        elif self.tab == "Stash":
            self._drop_stash()

    def _delete_branch(self) -> None:
        b = self._branch()
        if b is None:
            return
        st = self.status
        try:
            acts = A.delete_branch(b, st.branch if st and not st.detached else None)
        except A.Refused as e:
            self.say(e.message, error=True)
            return
        if b.remote:
            body = f"This runs git push {b.remote_name} --delete {b.short}: the branch is removed on the remote."
        else:
            body = f"The local branch {b.name} is deleted (git refuses if it is not merged)."

        async def flow() -> None:
            if await self.confirm(f"Delete {b.name}?", body, "Delete", danger=True):
                await self.run_actions(acts, f"Deleted {b.name}")

        self.start(flow())

    def _drop_stash(self) -> None:
        s = self.selected_stash()
        if s is None:
            return

        async def flow() -> None:
            if await self.confirm(f"Drop {s.ref}?", f"“{s.message}” is thrown away. This can't be undone.", "Drop", danger=True):
                await self.run_actions(A.drop(s.ref), f"Dropped {s.ref}")

        self.start(flow())

    def action_pop(self) -> None:
        s = self.selected_stash() if self.tab == "Stash" else None
        if s is None:
            return

        async def flow() -> None:
            body = f"“{s.message}” is applied to the working tree and removed from the stash list."
            if await self.confirm(f"Pop {s.ref}?", body, "Pop"):
                await self.run_actions(A.pop(s.ref), f"Popped {s.ref}")

        self.start(flow())

    # [2] Changes
    def _change_data(self) -> tuple[Any, ...] | None:
        item = self.rows("changes").current
        return item.data if item and isinstance(item.data, tuple) else None

    def action_stage_toggle(self) -> None:
        data = self._change_data()
        st = self.status
        if data is None or st is None:
            return
        if data[0] == "stash":
            self.say("Stash files can't be staged; pop the stash first")
            return
        staged = [c for c in st.changes if c.staged]
        unstaged = [c for c in st.changes if c.unstaged]
        if data[0] == "dir":
            group, path = data[1], data[2]
            if group not in ("S", "U"):
                self.say("Stash files can't be staged; pop the stash first")
                return
            inside = self._dir_changes(group, path)
            if group == "S":
                acts, done = A.unstage(inside, st.unborn), f"Unstaged {len(inside)} files in {path}"
            else:
                acts, done = A.stage(inside), f"Staged {len(inside)} files in {path}"
        elif data == ("group", "S"):
            acts, done = A.unstage_all(st.unborn), f"Unstaged {len(staged)} files"
        elif data == ("group", "U"):
            acts, done = A.stage_all(), f"Staged {len(unstaged)} files"
        elif data[0] == "S":
            acts, done = A.unstage([data[1]], st.unborn), f"Unstaged {data[1].path}"
        else:
            acts, done = A.stage([data[1]]), f"Staged {data[1].path}"
        self.start(self.run_actions(acts, done))

    # The commit box -------------------------------------------------------------
    def _placeholder(self) -> str:
        return f"Message (enter: {COMMIT_MODES[self.commit_mode]})"

    @property
    def commit_input(self) -> CommitInput:
        return self.query_one("#commit-msg", CommitInput)

    def action_focus_changes(self) -> None:
        self.rows("changes").focus()

    def action_commit_box(self, mode: str) -> None:
        """c, C, a: choose what enter in the commit box does, and go to the box."""
        st = self.status
        if st is None or self.tab == "Stash":
            return
        box = self.commit_input
        if mode == "amend":
            if st.unborn:
                self.say("Nothing to amend: there are no commits yet", error=True)
                return
            try:
                self.amend_from = read_last_message(self.active)
            except GitError as e:
                self.say(e.message, error=True)
                return
            if not box.value.strip():
                box.value = self.amend_from[0]
        self.commit_mode = mode
        box.placeholder = self._placeholder()
        box.focus()
        self.update_keys()

    def on_input_submitted(self, event: Input.Submitted) -> None:
        if event.input.id == "commit-msg":
            event.stop()
            self.start(self._commit_from_box(event.value.strip()))

    async def _commit_from_box(self, message: str) -> None:
        st = self.status
        if st is None:
            return
        mode = self.commit_mode
        staged = len([c for c in st.changes if c.staged])
        if not message:
            self.say("Write a commit message first", error=True)
            return
        if mode == "amend":
            subject, body = self.amend_from or ("", "")
            if st.upstream and not st.ahead and not st.upstream_gone:
                text = f"The last commit is already on {st.upstream}. Amending rewrites it, so the next push needs --force."
                if not await self.confirm("Amend a pushed commit?", text, "Amend", danger=True):
                    return
            # The box holds one line: unchanged, the whole message is kept; changed, the old body stays under it.
            acts = A.amend(None) if message == subject else A.amend(message, body)
            done = f"Amended: {message}"
        else:
            if not staged:
                self.say("Nothing staged to commit", error=True)
                return
            try:
                acts = A.commit_push(message, st) if mode == "push" else A.commit(message)
            except A.Refused as e:
                self.say(e.message, error=True)
                return
            done = f"Committed{' and pushed' if mode == 'push' else ''}: {message}"
        if await self.run_actions(acts, done):
            box = self.commit_input
            box.value = ""
            self.commit_mode, self.amend_from = "commit", None
            box.placeholder = self._placeholder()
            self.rows("changes").focus()

    # Stash ---------------------------------------------------------------------
    def action_stash(self) -> None:
        st = self.status
        if st is None or self.tab == "Stash":
            return
        if not st.changes:
            self.say("Nothing to stash")
            return
        staged = [c for c in st.changes if c.staged]
        tracked = [c for c in st.changes if c.unstaged != "U"]
        body = (
            "What goes into the new stash and leaves the working tree:\n"
            "All: every change, untracked files included.\n"
            "Tracked: changes to files git already tracks.\n"
            "Staged: only the staged changes (git 2.35 or newer)."
        )
        choices = [("all", "All · enter"), ("tracked", "Tracked"), ("staged", "Staged")]

        async def flow() -> None:
            self.call_after_refresh(self.update_keys)
            choice = await self.push_screen_wait(ChoiceDialog("Stash changes", body, choices))
            self.update_keys()
            if choice == "all":
                await self.run_actions(A.stash_all(), "Stashed all changes")
            elif choice == "tracked":
                if not tracked:
                    self.say("Only untracked files changed; choose All to stash them", error=True)
                    return
                await self.run_actions(A.stash_tracked(), f"Stashed {len(tracked)} tracked files")
            elif choice == "staged":
                if not staged:
                    self.say("Nothing staged to stash", error=True)
                    return
                if A.git_version(self.active) < (2, 35):
                    self.say("Stashing only staged changes needs git 2.35 or newer", error=True)
                    return
                await self.run_actions(A.stash_staged(), f"Stashed {len(staged)} staged files")

        self.start(flow())

    def action_apply_stash(self) -> None:
        s = self.selected_stash() if self.tab == "Stash" else None
        if s is None:
            return

        async def flow() -> None:
            body = f"“{s.message}” is applied to the working tree and stays in the stash list."
            if await self.confirm(f"Apply {s.ref}?", body, "Apply"):
                await self.run_actions(A.apply_stash(s.ref), f"Applied {s.ref}")

        self.start(flow())

    def _dir_changes(self, group: str, path: str) -> list[FileChange]:
        st = self.status
        if st is None:
            return []
        return [c for c in st.changes if (c.staged if group == "S" else c.unstaged) and c.path.startswith(path + "/")]

    def action_toggle_changes_tree(self) -> None:
        self.changes_tree = not self.changes_tree
        self.rebuild_changes()
        self.update_titles()
        self.update_keys()

    def action_fold_change_dir(self) -> None:
        data = self._change_data()
        if data and data[0] == "dir":
            self.changes_folded ^= {f"{data[1]}:{data[2]}"}
            self.rebuild_changes()

    def _discard_dir(self, group: str, path: str) -> None:
        inside = self._dir_changes(group, path)
        if group not in ("S", "U") or not inside:
            return
        staged = group == "S"
        nested = [c.path for c in inside if c.unstaged == "U" and c.path.endswith("/")]
        if nested:
            self.say(f"{nested[0]} is another git repository; gitpane does not delete it", error=True)
            return
        acts = [a for c in inside for a in A.discard(c, staged)]
        what = "All changes, staged and not," if staged else "The unstaged changes"
        body = f"{what} to the {len(inside)} files in {path} are thrown away. New and untracked files there are deleted."

        async def flow() -> None:
            if await self.confirm(f"Discard changes in {path}?", body, "Discard", danger=True):
                await self.run_actions(acts, f"Discarded {len(inside)} files in {path}")

        self.start(flow())

    def action_discard(self) -> None:
        data = self._change_data()
        if data is not None and data[0] == "dir":
            self._discard_dir(data[1], data[2])
            return
        if data is None or data[0] not in ("S", "U"):
            if data is not None and data[0] == "group":
                self.say("Pick a file to discard (D discards all)")
            return
        c: FileChange = data[1]
        staged = data[0] == "S"
        if c.unstaged == "U" and c.path.endswith("/"):  # with -uall only a nested repository shows as dir/
            self.say(f"{c.path} is another git repository; gitpane does not delete it", error=True)
            return
        if staged:
            body = f"All changes to {c.path}, staged and not, are thrown away."
            if c.staged == "A":
                body += " The new file is deleted."
            elif c.staged == "R" and c.orig:
                body = f"The rename is undone: {c.orig} is restored as in the last commit and {c.path} is deleted."
        else:
            body = f"The unstaged changes to {c.path} are thrown away."
            if c.unstaged == "U":
                body += " The untracked file is deleted."

        async def flow() -> None:
            if await self.confirm("Discard changes?", body, "Discard", danger=True):
                await self.run_actions(A.discard(c, staged), f"Discarded {c.path}")

        self.start(flow())

    def action_discard_all(self) -> None:
        st = self.status
        if st is None or self.tab == "Stash":
            return
        if not st.changes:
            self.say("Nothing to discard")
            return
        name = self.name_of(self.active)
        body = f"Every change in {name} is thrown away ({len(st.changes)} files). Untracked files are deleted too. This can't be undone."

        async def flow() -> None:
            if await self.confirm("Discard all changes?", body, "Discard all", danger=True):
                await self.run_actions(A.discard_all(st.unborn), f"Discarded all changes in {name}")

        self.start(flow())

    # [3] Graph
    def _commit(self) -> Commit | None:
        item = self.rows("graph").current
        return item.data[1] if item and isinstance(item.data, tuple) else None

    def action_expand(self) -> None:
        item = self.rows("graph").current
        if item and isinstance(item.data, tuple) and item.data[0] == "dir":
            self.folded ^= {f"{item.data[1].hash}:{item.data[2]}"}
            self.rebuild_graph()
            return
        if not item or not isinstance(item.data, tuple) or item.data[0] != "commit":
            return
        c: Commit = item.data[1]
        if c.hash in self.expanded:
            self.expanded.discard(c.hash)
        else:
            if c.hash not in self.commit_files:
                try:
                    parent = c.parents[0] if c.parents else None
                    self.commit_files[c.hash] = read_commit_files(self.active, c.hash, parent)
                except GitError as e:
                    self.say(e.message, error=True)
                    return
            self.expanded.add(c.hash)
        self.rebuild_graph()
        self.update_view()

    def action_toggle_tree(self) -> None:
        self.tree_mode = not self.tree_mode
        self.rebuild_graph()
        self.update_titles()
        self.update_keys()

    def action_checkout_commit(self) -> None:
        c = self._commit()
        if c is None:
            return

        async def flow() -> None:
            if await self.confirm(f"Check out {c.hash[:7]}?", f"“{c.subject}”. HEAD will be detached (no branch).", "Check out"):
                await self.run_actions(A.checkout_commit(c.hash), f"HEAD is now at {c.hash[:7]}")

        self.start(flow())

    def action_revert(self) -> None:
        c = self._commit()
        if c is None:
            return
        st = self.status
        where = st.branch if st and st.branch and not st.detached else "the detached HEAD"

        async def flow() -> None:
            if await self.confirm(f"Revert {c.hash[:7]}?", f"A new commit on {where} undoes “{c.subject}”.", "Revert"):
                await self.run_actions(A.revert(c.hash, len(c.parents) > 1), f"Reverted {c.hash[:7]}")

        self.start(flow())

    def action_open_commit(self) -> None:
        c = self._commit()
        if c is None:
            return
        try:
            remotes = git(self.active, "remote").split()
            remote = "origin" if "origin" in remotes else (remotes[0] if remotes else None)
            url = A.commit_url(git(self.active, "remote", "get-url", remote).strip(), c.hash) if remote else None
        except GitError as e:
            self.say(e.message, error=True)
            return
        if url is None:
            self.say("No web remote to open this commit on", error=True)
            return
        self.open_url(url)
        self.say(f"Opened {url}")

    def action_edit_in_vim(self) -> None:
        if self.source is None:
            self.say("Pick a file to open in vim")
            return
        self.start(self._vimdiff(self.source, self.active))

    async def _vimdiff(self, src: Source, repo: Path) -> None:
        vim = A.find_vim()
        if vim is None:
            self.say("vim not found; install it or add it to PATH", error=True)
            return
        error = ""
        with tempfile.TemporaryDirectory(prefix="gitpane-", ignore_cleanup_errors=True) as tmp:
            old, new = await asyncio.to_thread(vimdiff_files, repo, src, Path(tmp))
            try:
                with self.suspend():
                    try:  # never raise out of suspend(): Textual would not resume the app
                        subprocess.run([vim, "-d", str(old), str(new), "-c", "wincmd l"])
                    except OSError as e:
                        error = str(e)
                        A.wait_key(error)
            except SuspendNotSupported:
                error = "vim needs a real terminal"
        if error:
            self.say(error, error=True)
        self.reload()

    def action_copy_hash(self) -> None:
        c = self._commit()
        if c is None:
            return
        self.copy_to_clipboard(c.hash)
        self.say(f"Copied {c.hash}")
