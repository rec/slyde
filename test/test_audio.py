import wave
from collections.abc import Callable
from contextlib import closing
from fractions import Fraction
from json import dumps, loads
from os import getenv
from pathlib import Path
from threading import Event
from time import monotonic, sleep

import pytest
from PySide6.QtCore import QSettings
from PySide6.QtMultimedia import QAudioFormat, QtAudio
from PySide6.QtWidgets import QApplication
from ufor.slideshow_playback import PlaybackAction

from slyde import audio
from slyde.assets import read_show
from slyde.media import prepare_show
from slyde.player import AudioPosition, Player, State
from slyde.window import Window

FIXTURES = Path(__file__).parent / 'fixtures'


class Clock:
    def __init__(self) -> None:
        self.nanoseconds = 0

    def __call__(self) -> int:
        return self.nanoseconds


@pytest.fixture
def accompanied_show(tmp_path: Path) -> Path:
    paths = ('probe.png', 'probe.mp4', 'probe.wav')
    for path in paths:
        (tmp_path / path).write_bytes((FIXTURES / path).read_bytes())
    document = loads((FIXTURES / 'probe.json').read_text())
    body = document['body']
    # Keep the independent transport tests free of native video activity.
    body['items'][1].update(
        asset='red',
        source_start=None,
        source_end=None,
        visual_kind='image',
        advance='manual',
    )
    body['items'].append(
        {'name': 'end', 'asset': 'red', 'duration': 1000, 'alt': 'Last image'}
    )
    body['transitions'] = []
    path = tmp_path / 'show.json'
    path.write_text(dumps(document))
    return path


def test_preparation_leases_the_selected_wave_frames(accompanied_show: Path) -> None:
    with closing(prepare_show(accompanied_show, Event())) as prepared:
        assert prepared.audio is not None
        assert (prepared.audio.first_frame, prepared.audio.end_frame) == (7200, 76800)
        path = prepared.audio.pcm.path
        assert path.is_file()
    assert not path.exists()


@pytest.mark.parametrize(
    ('policy', 'waiting_us', 'runs_while_waiting', 'after_next_us'),
    [
        ('continue', 2_500_000, True, 2_500_000),
        ('pause', 1_500_000, False, 1_500_000),
        ('seek', 3_000_000, True, 2_000_000),
    ],
)
def test_audio_clock_distinguishes_manual_policies_during_jumps_and_pause(
    accompanied_show: Path,
    policy: str,
    waiting_us: int,
    runs_while_waiting: bool,
    after_next_us: int,
) -> None:
    document = loads(accompanied_show.read_text())
    document['body']['manual_audio'] = policy
    accompanied_show.write_text(dumps(document))
    clock = Clock()
    player = Player(read_show(accompanied_show), clock)
    player.play()
    clock.nanoseconds = 500_000_000
    player.move(PlaybackAction.next)
    clock.nanoseconds = 2_500_000_000
    player.wake()
    assert player.audio_position is not None
    assert player.audio_position.time_us == waiting_us
    assert player.audio_position.running is runs_while_waiting
    player.move(PlaybackAction.next)
    assert player.audio_position is not None
    assert player.audio_position.time_us == after_next_us
    player.toggle_pause()
    clock.nanoseconds = 3_000_000_000
    assert player.audio_position is not None
    assert player.audio_position.time_us == after_next_us
    assert not player.audio_position.running
    player.toggle_pause()
    clock.nanoseconds = 3_100_000_000
    assert player.audio_position is not None
    assert player.audio_position.time_us == after_next_us + 100_000
    assert player.audio_position.running


def test_output_pushes_only_pcm_frames_in_the_half_open_source_range(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source = audio.prepare_pcm(FIXTURES / 'probe.wav', Fraction(10), Fraction(73))
    assert (source.first_frame, source.end_frame) == (1, 4)
    with wave.open(str(source.pcm.path)) as wave_file:
        wave_file.setpos(1)
        expected = wave_file.readframes(3)

    class Device:
        def isFormatSupported(self, format: QAudioFormat) -> bool:
            return format.bytesPerFrame() == 2 and format.sampleRate() == 48_000

    class Sink:
        def __init__(self, device: Device, format: QAudioFormat) -> None:
            self.received = bytearray()

        def setBufferSize(self, size: int) -> None:
            pass

        def reset(self) -> None:
            pass

        def start(self) -> 'Sink':
            return self

        def error(self) -> QtAudio.Error:
            return QtAudio.Error.NoError

        def state(self) -> QtAudio.State:
            return QtAudio.State.ActiveState

        def processedUSecs(self) -> int:
            return 0

        def bytesFree(self) -> int:
            return 1024

        def write(self, data: bytes) -> int:
            self.received.extend(data)
            return len(data)

    monkeypatch.setattr(audio, 'QAudioSink', Sink)
    with closing(audio.AudioOutput(source, Device())) as output:
        output.synchronize(AudioPosition(Fraction(0), None, True))
        assert output.sink.received == expected


def test_fractional_audio_range_cannot_extend_past_the_file() -> None:
    with pytest.raises(ValueError, match='within the WAV'):
        audio.prepare_pcm(FIXTURES / 'probe.wav', Fraction(0), Fraction(2_000_001))


@pytest.mark.skipif(
    not getenv('SLYDE_VERIFY_AUDIO_VIDEO'),
    reason='requires a dedicated Qt audio output',
)
def test_observed_audio_video_positions_on_a_dedicated_output(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv('QT_QPA_PLATFORM', 'offscreen')
    app = QApplication([])
    window = Window()
    report = tmp_path / 'run.json'
    window.run_output = report
    window.settings = QSettings(
        str(tmp_path / 'settings.ini'), QSettings.Format.IniFormat
    )

    def wait_until(ready: Callable[[], bool]) -> None:
        deadline = monotonic() + 8
        while not ready() and monotonic() < deadline:
            app.processEvents()
            sleep(0.01)
        assert ready(), window.status.text()

    try:
        window.show()
        window.load(FIXTURES / 'probe.json')
        wait_until(lambda: window.player is not None)
        actions = {a.text(): a for a in window.menuBar().actions()[0].menu().actions()}
        actions['Play'].trigger()
        wait_until(lambda: report.is_file())
        assert window.player is not None and window.player.state == State.finished
        saved = loads(report.read_text())
        events = saved['observations']
        paired = [
            e
            for e in events
            if e['action'] == 'painted'
            and 'clip' in e['video_pts_us']
            and e['audio_range_us'] is not None
        ]
        assert paired
        # Clip starts at score 700 ms and source 500 ms. The raw WAV output
        # and submitted video frame must agree with that 200 ms offset.
        drift = max(
            abs(e['audio_range_us'] - (200_000 + e['video_pts_us']['clip']))
            for e in paired
        )
        print(f'Maximum observed time difference on virtual output: {drift} µs')
        assert drift <= 200_000
        assert any(
            e['caption'] == 'Test pattern' and e['audio_range_us'] >= 700_000
            for e in paired
        )
    finally:
        window.close()
        app.shutdown()
