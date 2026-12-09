import os
from contextlib import closing
from errno import ENXIO
from pathlib import Path
from shutil import which
from signal import SIGINT
from subprocess import DEVNULL, Popen
from time import monotonic, sleep

import pytest

from slyde.preparation import Preparation


def test_preparation_retains_video_and_accompaniment_together() -> None:
    score = Path(__file__).parent / 'fixtures' / 'probe.json'
    with closing(Preparation(score, None)) as preparation:
        preparation.process.wait(timeout=30)
        with closing(preparation.take_show()) as show:
            assert show.audio is not None
            audio_path = show.audio.pcm.path
            video_path = show.videos['clip'].path
            assert audio_path.is_file()
            assert video_path.is_file()
    assert not audio_path.exists()
    assert not video_path.exists()


@pytest.mark.skipif(not hasattr(os, 'mkfifo'), reason='requires POSIX named pipes')
def test_cli_interrupt_reaps_a_worker_blocked_reading_the_score(tmp_path: Path) -> None:
    executable = which('slyde')
    assert executable is not None
    score = tmp_path / 'waiting.json'
    os.mkfifo(score)
    env = {**os.environ, 'TMPDIR': str(tmp_path)}
    with Popen(
        [executable, 'check', str(score)], env=env, stdout=DEVNULL, stderr=DEVNULL
    ) as process:
        writer = None
        try:
            deadline = monotonic() + 8
            while writer is None and monotonic() < deadline:
                try:
                    writer = os.open(score, os.O_WRONLY | os.O_NONBLOCK)
                except OSError as error:
                    if error.errno != ENXIO:
                        raise
                    sleep(0.01)
            assert writer is not None
            assert list(tmp_path.glob('slyde-prepare-*'))
            # Keep the pipe open without writing. EOF cannot unblock the
            # worker, so success requires terminating and reaping the child.
            process.send_signal(SIGINT)
            assert process.wait(timeout=3) == 130
            assert not list(tmp_path.glob('slyde-prepare-*'))
        finally:
            if writer is not None:
                os.close(writer)
            if process.poll() is None:
                process.kill()
