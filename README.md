# gitpane

A terminal git app laid out like VS Code's Source Control view: pick a repository, see what
changed, stage and commit, and read the history as a graph. The diff view is read-only; gitpane
only changes files through git commands, and every command that changes or throws away work
asks first.

```
╭─ [1]─Status ─ Branches ─ Stash ─╮╭─ [4]─Side by side ─ Inline ─ src/app.py ─────╮
│ ✓ alpha → main        2 changed ││   1 print('hello')   │   1 print('hello')     │
╰─────────────────────────────────╯│   2 x = 1            │   2 x = 10             │
╭─ [2]─Changes ───────────────────╮│                                               │
│ Staged Changes                1 ││                                               │
│ app.py src                    M ││                                               │
╰─────────────────────────────────╯│                                               │
╭─ [3]─Graph ─ list ──────────────╮│                                               │
│ ●─╮ ▸ [HEAD → main] Merge …     ││                                               │
╰─────────────────────────────────╯╰───────────────────────────────────────────────╯
```

## Install

Needs Python 3.11+, [uv](https://docs.astral.sh/uv/) and git.

```sh
uv tool install .          # from a checkout
gitpane                    # in a repo, or in a folder that holds repos
```

## Which repos are listed

There is no config file. gitpane lists the repo that contains the current directory (if any) and
every repo up to two folders below it, skipping hidden folders and `node_modules`, `.venv`,
`venv`, `__pycache__`, `target`, `dist`, `build`.

## Keys

Everywhere: `1`–`4` focus a panel (or click it), `q` quits (`ctrl+c` anywhere).

| Panel | Keys |
|---|---|
| [1] Status | `↑` `↓` choose repo · `←` `→` tabs · `Y` sync (pull, then push) · `f` fetch |
| [1] Branches | `enter` switch (a remote branch gets a local tracking branch) · `n` new branch · `d` delete |
| [1] Stash | `p` pop · `d` drop (the selected stash's files show in [2]) |
| [2] Changes | `space` stage / unstage (file or whole group) · `c` commit · `s` stash all (`-u`) · `d` discard · `D` discard all |
| [3] Graph | `enter` expand / fold · `s` check out commit · `r` revert · `c` copy hash · `t` tree / list |
| [4] View | `v` side by side / inline · `↑` `↓` `j` `k` `pgup` `pgdn` `g` `G` scroll · `]` `[` next / previous change · `←` `→` pan · `esc` back |

Dialogs: `enter` confirms, `esc` cancels.

Mouse: click a panel, row or tab; the wheel scrolls; clicking a commit expands it. Drag the
border between the left column and [4] to change the width, or the borders between [1], [2] and
[3] to change their heights (a border turns blue when it can be dragged). Double-click a border
to go back to the default sizes.

## Git that asks for something

Fetch, pull, push, sync, deleting a remote branch, commit and revert run with gitpane stepped
aside: your normal terminal shows while git runs, so SSH passphrases, HTTPS logins, GPG pinentry
and hooks that ask questions work as in a shell. gitpane comes back when git finishes and shows
git's last line.

## Development

```sh
uv sync
uv run pytest
```
