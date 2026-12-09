<h1 align="center">gitpane</h1>

<p align="center">
  <b>VS Code's Source Control view, in your terminal.</b><br>
  Pick a repository, see what changed, stage and commit, and read the history as a graph.
</p>

<p align="center">
  <img src="assets/demo.svg" alt="gitpane: four panels — repositories, changes, graph and a side-by-side diff — being used to stage, commit and browse history" width="100%">
</p>

- **Every repository at once:** open it in a folder and it lists all the repositories below it,
  with what changed in each.
- **Diffs like VS Code's:** side by side or inline, with syntax colours, the changed words
  highlighted, unchanged regions folded, a change map as the scrollbar, a draggable middle
  line and each side scrolling sideways on its own.
- **Changes as a list or a tree,** with a commit box: commit, commit & push, or amend.
- **The history as a graph,** with branches, tags and the files of each commit.
- **A command palette** (`Ctrl + P`) with every action.
- **Safe by design:** the diff view is read-only, gitpane only changes files through git
  commands, and anything that changes or throws away work asks first.

## Requirements

| Need | Version | Check it | Why |
|---|---|---|---|
| [uv](https://docs.astral.sh/uv/getting-started/installation/) | any recent | `uv --version` | installs gitpane in its own environment, and fetches Python 3.11+ if you don't have it |
| [git](https://git-scm.com/downloads) | 2.23 or newer | `git --version` | gitpane runs your own `git` (it uses `git switch` / `git restore`) |

## Install

```sh
uv tool install git+https://github.com/xiangfengyepan/gitpane.git
```

To try it without installing anything:

```sh
uvx --from git+https://github.com/xiangfengyepan/gitpane.git gitpane
```

If you have an SSH key on your GitHub account, you can use SSH instead
(without a key, GitHub refuses SSH even for a public repository):

```sh
uv tool install git+ssh://git@github.com/xiangfengyepan/gitpane.git
uvx --from git+ssh://git@github.com/xiangfengyepan/gitpane.git gitpane
```

Update and uninstall:

```sh
uv tool upgrade gitpane
uv tool uninstall gitpane
```

## Usage

```sh
gitpane            # in a repository, or in a folder that holds repositories
```

The bottom line always shows the keys of the focused panel. Keys that work everywhere:

| Key | What it does |
|---|---|
| `1`–`4` | focus a panel |
| `Ctrl + 1`–`4` or `F1`–`F4` | collapse a panel to its title, or bring it back (`F1`–`F4` work in every terminal; Windows Terminal keeps `Ctrl + 1`–`9` for its tabs) |
| `Ctrl + P` | command palette: type part of an action's name and press `Enter` |
| `/` | search the focused panel; `/` then `Enter` finds the next match |
| `:` | run a one-line command in the repository; its output shows in [4] and `Esc` goes back (the last command is filled in; no terminal, so it stops after 2 minutes) |
| `R` | refresh: read everything from git again, e.g. after editing `.git/info/exclude` |
| `q` | quit (`Ctrl + C` does not quit) |

These keys are not repeated on the bottom line.

## Development

```sh
uv sync          # create .venv with the dev tools
uv run pytest    # the test suite (about 25 s)
```

## License

[MIT](LICENSE)
