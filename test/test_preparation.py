import os
from errno import ENXIO
from pathlib import Path
from shutil import which
from signal import SIGINT
from subprocess import DEVNULL, Popen
from time import monotonic, sleep

import pytest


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
