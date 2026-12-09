"""The command palette lists gitpane's own commands and runs them."""

from __future__ import annotations

from conftest import commit, write
from test_app import SIZE, settle, titles
from textual.command import CommandPalette

from gitpane.app import GitpaneApp
from gitpane.commands import COMMANDS


def test_every_command_is_an_existing_action():
    from gitpane.widgets.view import DiffView

    for name, _, target, action in COMMANDS:
        cls = DiffView if target == "view" else GitpaneApp
        assert hasattr(cls, f"action_{action.split('(')[0]}"), name


async def test_palette_finds_and_runs_a_command(make_repo):
    repo = make_repo()
    commit(repo, {"src/a.py": "a\n"})
    write(repo, {"src/a.py": "b\n"})
    app = GitpaneApp([repo])
    async with app.run_test(size=SIZE) as pilot:
        await settle(pilot, app)
        await pilot.press("ctrl+p")
        await pilot.pause()
        assert isinstance(app.screen, CommandPalette)
        await pilot.press(*"changes tree")
        await pilot.pause(0.5)
        await pilot.press("enter")
        await pilot.pause(0.2)
        assert titles(app)["changes"].endswith("tree")
        await pilot.press("ctrl+p", *"wrap lines")
        await pilot.pause(0.5)
        await pilot.press("enter")
        await pilot.pause(0.2)
        assert app.view.wrap
