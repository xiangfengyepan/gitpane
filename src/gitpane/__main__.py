"""`gitpane` entry point."""

from __future__ import annotations

import sys
from pathlib import Path

from .repos import discover


def main() -> None:
    repos = discover(Path.cwd())
    if not repos:
        print("gitpane: no git repository here or below", file=sys.stderr)
        sys.exit(1)
    from .app import GitpaneApp

    GitpaneApp(repos).run()


if __name__ == "__main__":
    main()
