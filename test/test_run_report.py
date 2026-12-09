from json import loads
from pathlib import Path

import pytest

from slyde import run_report
from slyde.assets import read_show
from slyde.run_report import RunReport

SCORE = Path(__file__).parent / 'fixtures' / 'probe.json'


def test_run_report_keeps_elapsed_time_and_playback_time_separate(
    tmp_path: Path,
) -> None:
    times = (0, 0, 1_000_000_000, 6_000_000_000, 7_000_000_000)
    report = RunReport(read_show(SCORE), SCORE, iter(times).__next__)
    report.record('play', 0)
    report.record('pause', 1000)
    report.record('resume', 1000)
    report.finish('stopped', 2000, None)
    target = tmp_path / 'run.json'
    report.save(target)
    output = loads(target.read_text())
    assert output['format'] == 'slyde-run'
    assert output['version'] == 1
    assert output['termination'] == 'stopped'
    assert [
        (e['tick'], e['ordinal'], e['playback_tick'], e['action'])
        for e in output['observations']
    ] == [
        (0, 0, 0, 'play'),
        (1000, 1, 1000, 'pause'),
        (6000, 2, 1000, 'resume'),
        (7000, 3, 2000, 'end'),
    ]


def test_failed_atomic_publication_keeps_target_and_run(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    target = tmp_path / 'run.json'
    target.write_text('previous report')
    report = RunReport(read_show(SCORE), SCORE)
    report.record('play', 0)

    def no_space(fd: int) -> None:
        raise OSError('Disk full')

    with monkeypatch.context() as patch:
        patch.setattr(run_report, 'fsync', no_space)
        with pytest.raises(OSError, match='Disk full'):
            report.save(target)
    assert target.read_text() == 'previous report'
    assert list(tmp_path.iterdir()) == [target]
    with pytest.raises(ValueError, match='separate from the source'):
        report.save(SCORE)
    report.save(target)
    assert loads(target.read_text())['observations'][0]['action'] == 'play'
