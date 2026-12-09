"""The command palette (ctrl+p): every gitpane action, found by typing part of its name."""

from __future__ import annotations

from typing import Any, Callable

from textual.command import DiscoveryHit, Hit, Hits, Provider

# (name, help, "app" or "view", action): the action runs as if its key had been pressed.
COMMANDS: list[tuple[str, str, str, str]] = [
    ("Commit staged files", "c in [2]", "app", "commit_box('commit')"),
    ("Commit & push", "C in [2]", "app", "commit_box('push')"),
    ("Amend last commit", "a in [2]", "app", "commit_box('amend')"),
    ("Stage / unstage selection", "space in [2]", "app", "stage_toggle"),
    ("Stash changes", "s in [2]", "app", "stash"),
    ("Discard selection", "d in [2]", "app", "discard"),
    ("Discard all changes", "D in [2]", "app", "discard_all"),
    ("Changes: list / tree view", "t in [2]", "app", "toggle_changes_tree"),
    ("Sync: pull, then push", "Y in [1]", "app", "sync(True)"),
    ("Fetch", "f in [1]", "app", "fetch(True)"),
    ("New branch", "n in [1] Branches", "app", "new_branch(True)"),
    ("Graph: list / tree view", "t in [3]", "app", "toggle_tree"),
    ("Checkout selected commit", "s in [3]", "app", "checkout_commit"),
    ("Revert selected commit", "r in [3]", "app", "revert"),
    ("Copy commit hash", "c in [3]", "app", "copy_hash"),
    ("Open commit on the web", "o in [3]", "app", "open_commit"),
    ("Diff: side by side / inline", "v in [4]", "view", "toggle_layout"),
    ("Diff: hide / show unchanged regions", "z in [4]", "view", "toggle_unchanged"),
    ("Diff: ignore whitespace on / off", "i in [4]", "view", "toggle_whitespace"),
    ("Diff: wrap lines on / off", "w in [4]", "view", "toggle_wrap"),
    ("Diff: next change", "] in [4]", "view", "change(1)"),
    ("Diff: previous change", "[ in [4]", "view", "change(-1)"),
    ("Edit in vim", "e in [4]", "app", "edit_in_vim"),
    ("Search the focused panel", "/", "app", "search"),
    ("Run a command in the repository", ":", "app", "command"),
    ("Refresh", "R", "app", "refresh"),
    *((f"Focus panel [{n}]", str(n), "app", f"focus_panel({n})") for n in range(1, 5)),
    *((f"Collapse / expand panel [{n}]", f"F{n}", "app", f"collapse_panel({n})") for n in range(1, 5)),
    ("Quit", "q", "app", "quit_panel"),
]


class GitpaneCommands(Provider):
    def _runner(self, target: str, action: str) -> Callable[[], Any]:
        app: Any = self.app

        async def run() -> None:
            await app.run_action(action, app.view if target == "view" else app)

        return run

    async def discover(self) -> Hits:
        for name, keys, target, action in COMMANDS:
            yield DiscoveryHit(name, self._runner(target, action), help=keys)

    async def search(self, query: str) -> Hits:
        matcher = self.matcher(query)
        for name, keys, target, action in COMMANDS:
            score = matcher.match(name)
            if score > 0:
                yield Hit(score, matcher.highlight(name), self._runner(target, action), help=keys)
