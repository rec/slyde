import os
from hashlib import sha256
from json import loads
from pathlib import Path

import pytest
from ufor.contribution import Contribution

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
    sidecar = tmp_path / 'run.json.contribution.json'
    contribution = Contribution.model_validate_json(sidecar.read_bytes())
    assert contribution.external
    (segment,) = contribution.playback
    ticks = segment.session_ticks()
    assert ticks and ticks[2] - ticks[1] == 5_000_000_000
    assert segment.events[2].playback_tick == 1000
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
        patch.setattr(os, 'fsync', no_space)
        with pytest.raises(OSError, match='Disk full'):
            report.save(target)
    assert target.read_text() == 'previous report'
    assert list(tmp_path.iterdir()) == [target]
    with pytest.raises(ValueError, match='separate from the source'):
        report.save(SCORE)
    report.save(target)
    assert loads(target.read_text())['observations'][0]['action'] == 'play'


def test_saved_contribution_identifies_actual_score_and_report_bytes(
    tmp_path: Path,
) -> None:
    source = tmp_path / 'slides.json'
    source.write_bytes(SCORE.read_bytes() + b'  \n')
    report = RunReport(read_show(source), source)
    report.finish('stopped', 0, None)
    target = tmp_path / 'show.json'
    report.save(target)
    manifest = Contribution.model_validate_json(
        (tmp_path / 'show.json.contribution.json').read_bytes()
    )
    assert not manifest.external
    assert [f.role for f in manifest.files] == ['observation', 'score']
    for entry in manifest.files:
        assert entry.content
        data = (tmp_path / entry.path).read_bytes()
        assert entry.content.sha256 == sha256(data).hexdigest()
        assert entry.content.byte_length == len(data)
        assert entry.content.sha256 != report.digest


def test_sidecar_can_never_overwrite_the_score(tmp_path: Path) -> None:
    source = tmp_path / 'run.contribution.json'
    source.write_bytes(SCORE.read_bytes())
    report = RunReport(read_show(source), source)
    report.finish('stopped', 0, None)
    with pytest.raises(ValueError, match='separate'):
        report.save(tmp_path / 'run')
    assert source.read_bytes() == SCORE.read_bytes()


def test_unrelated_sidecar_survives_and_native_run_is_saved(tmp_path: Path) -> None:
    report = RunReport(read_show(SCORE), SCORE)
    report.finish('stopped', 0, None)
    sidecar = tmp_path / 'run.contribution.json'
    sidecar.write_text('unrelated')
    with pytest.raises(ValueError, match='Run saved, contribution failed'):
        report.save(tmp_path / 'run')
    assert sidecar.read_text() == 'unrelated'
    assert loads((tmp_path / 'run').read_text())['termination'] == 'stopped'
