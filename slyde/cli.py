"""Command-line entry points for the desktop player and package check."""

import sys
from contextlib import closing
from pathlib import Path
from signal import SIGINT, signal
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
    run_output: Path | None = None


class Check(BaseModel, frozen=True):
    """Validate a local show and its media without opening a window."""

    score: tyro.conf.Positional[Path] = tyro.MISSING


class Probe(BaseModel, frozen=True):
    """Check Qt image decoding, concurrent video seeks, and audio decoding."""

    still: tyro.conf.Positional[Path] = tyro.MISSING
    video: tyro.conf.Positional[Path] = tyro.MISSING
    audio: tyro.conf.Positional[Path] = tyro.MISSING
    audio_output: bool = False


def main() -> int:
    from PySide6.QtCore import QCoreApplication

    try:
        if len(sys.argv) == 1:
            return run_window(None, False, None)
        command = tyro.cli(Play | Check | Probe)
        if isinstance(command, Play):
            return run_window(
                command.score, command.fullscreen, command.display, command.run_output
            )
        if isinstance(command, Probe):
            from PySide6.QtWidgets import QApplication

            from .probe import check_audio_output, check_backend

            gui = QApplication(['slyde probe', '-platform', 'offscreen'])
            try:
                print(check_backend(command.still, command.video, command.audio))
                if command.audio_output:
                    print(check_audio_output(command.audio))
            finally:
                gui.quit()
            return 0
        app = QCoreApplication(['slyde'])
        cancelled = Event()
        previous = signal(SIGINT, lambda signum, frame: cancelled.set())
        try:
            with closing(prepare_show(command.score.absolute(), cancelled)) as show:
                if cancelled.is_set():
                    return 130
                count = len(show.score.body.items) - len(show.videos)
                accompaniment = (
                    'accompaniment verified' if show.audio else 'no accompaniment'
                )
                print(
                    f'{show.score.title}: {count} still images verified, '
                    f'{len(show.videos)} video slides verified, '
                    f'{len(show.captions)} caption tracks verified, {accompaniment}'
                )
        except (OSError, ValueError):
            if cancelled.is_set():
                return 130
            raise
        finally:
            signal(SIGINT, previous)
            app.quit()
        return 0
    except (OSError, ValueError) as error:
        print(f'slyde: {error}', file=sys.stderr)
        return 1
