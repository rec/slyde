"""Command-line entry points for the desktop player and package check."""

import sys
from pathlib import Path
from threading import Event

import tyro
from pydantic import BaseModel

from .media import prepare_show
from .window import run_window


class Play(BaseModel, frozen=True):
    """Open a local show and wait for Play."""

    score: tyro.conf.Positional[Path] = tyro.MISSING
    fullscreen: bool = False
    display: int | None = None


class Check(BaseModel, frozen=True):
    """Validate a local show and its image assets without opening a window."""

    score: tyro.conf.Positional[Path] = tyro.MISSING


def main() -> int:
    from PySide6.QtCore import QCoreApplication

    try:
        if len(sys.argv) == 1:
            return run_window(None, False, None)
        command = tyro.cli(Play | Check)
        if isinstance(command, Play):
            return run_window(command.score, command.fullscreen, command.display)
        app = QCoreApplication(['slyde check'])
        score, _ = prepare_show(command.score.absolute(), Event())
        print(f'{score.title}: {len(score.body.items)} still images verified')
        app.quit()
        return 0
    except (OSError, ValueError) as error:
        print(f'slyde: {error}', file=sys.stderr)
        return 1
