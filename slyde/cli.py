"""Command-line entry points for the desktop player and package check."""

import sys
from contextlib import closing
from pathlib import Path
from signal import SIGINT, signal
from threading import Event
from time import sleep

import tyro
from pydantic import BaseModel

from .preparation import WORKER_FLAG, Preparation, worker_main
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


def main(worker_executable: Path | None = None) -> int:
    from PySide6.QtCore import QCoreApplication

    if sys.argv[1:2] == [WORKER_FLAG]:
        return worker_main(sys.argv[2:])
    try:
        if len(sys.argv) == 1:
            return run_window(None, False, None, worker_executable=worker_executable)
        command = tyro.cli(Play | Check | Probe, prog='slyde')
        if isinstance(command, Play):
            return run_window(
                command.score,
                command.fullscreen,
                command.display,
                command.run_output,
                worker_executable=worker_executable,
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
            with closing(
                Preparation(command.score.absolute(), worker_executable)
            ) as job:
                while not job.ready() and not cancelled.is_set():
                    sleep(0.02)
                if cancelled.is_set():
                    return 130
                show = job.take_show()
            with closing(show):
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


if __name__ == '__main__':
    sys.exit(main())
