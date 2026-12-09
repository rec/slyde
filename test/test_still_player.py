from collections.abc import Callable
from contextlib import closing
from fractions import Fraction
from hashlib import sha256
from json import dumps, loads
from pathlib import Path
from shutil import which
from subprocess import run
from threading import Event
from time import monotonic, sleep

import pytest
from PySide6.QtCore import QMimeData, QPointF, QRectF, QSettings, Qt, QUrl
from PySide6.QtGui import QColor, QDragEnterEvent, QDropEvent, QImage
from PySide6.QtWidgets import QApplication
from reccy.runtime.assets import MediaKind
from ufor.slideshow import Fit
from ufor.slideshow_playback import PlaybackAction

from slyde.assets import MAX_IMAGE_BYTES, read_show, verified_asset_path
from slyde.media import image_target, prepare_show
from slyde.player import Player, State
from slyde.window import Surface, Window


class Clock:
    def __init__(self) -> None:
        self.nanoseconds = 0

    def __call__(self) -> int:
        return self.nanoseconds


@pytest.fixture
def show(tmp_path: Path) -> Path:
    image = QImage(4, 2, QImage.Format.Format_RGB32)
    image.fill(QColor('red'))
    for y in range(2):
        image.setPixelColor(2, y, QColor('blue'))
        image.setPixelColor(3, y, QColor('blue'))
    photo = tmp_path / 'photo.png'
    assert image.save(str(photo))
    data = photo.read_bytes()
    score = {
        'format': 'recs',
        'version': 4,
        'kind': 'slideshow',
        'name': 'demo',
        'title': 'Demo',
        'timebase': {'name': 'show', 'rate': {'numerator': 10}},
        'body': {
            'assets': [
                {
                    'name': 'photo',
                    'encoding': 'png',
                    'location': {'kind': 'relative_file', 'path': 'photo.png'},
                    'content': {
                        'byte_length': len(data),
                        'sha256': sha256(data).hexdigest(),
                    },
                }
            ],
            'items': [
                {
                    'name': 'one',
                    'asset': 'photo',
                    'duration': 2,
                    'alt': 'First',
                    'crop': {'x': 0.5, 'y': 0, 'width': 0.5, 'height': 1},
                    'rotation': 90,
                },
                {
                    'name': 'two',
                    'asset': 'photo',
                    'duration': 2,
                    'alt': 'Second',
                    'advance': 'manual',
                },
                {'name': 'three', 'asset': 'photo', 'duration': 2, 'alt': 'Third'},
            ],
        },
    }
    path = tmp_path / 'show.json'
    path.write_text(dumps(score))
    return path


def test_ready_profiles_verify_images_crop_and_bound_lookahead(show: Path) -> None:
    with closing(prepare_show(show, Event())) as prepared:
        images = prepared.images
    assert list(images) == ['one', 'two']
    first = images['one']
    assert (first.width(), first.height()) == (2, 2)
    assert first.pixelColor(0, 0) == QColor('blue')
    second = images['two']
    view = QRectF(0, 0, 100, 100)
    assert image_target(second, view, Fit.contain) == QRectF(0, 25, 100, 50)
    assert image_target(second, view, Fit.cover) == QRectF(-50, 0, 200, 100)
    assert image_target(second, view, Fit.stretch) == view


def test_changed_asset_never_reaches_the_decoder(show: Path) -> None:
    photo = show.with_name('photo.png')
    data = photo.read_bytes()
    photo.write_bytes(bytes([data[0] ^ 1]) + data[1:])
    with pytest.raises(
        ValueError, match=rf'one \(asset photo\).*{sha256(data).hexdigest()}'
    ):
        prepare_show(show, Event())


def test_leased_decoder_path_survives_changes_to_the_source(show: Path) -> None:
    asset = read_show(show).body.assets[0]
    original = show.with_name('photo.png')
    expected = original.read_bytes()
    with verified_asset_path(
        show.parent, asset, MAX_IMAGE_BYTES, MediaKind.image
    ) as path:
        original.write_bytes(b'changed')
        assert path.read_bytes() == expected
    assert not path.exists()


def test_exif_orientation_is_applied_before_crop(show: Path) -> None:
    photo = show.with_name('oriented.jpg')
    source = QImage(str(show.with_name('photo.png'))).scaled(32, 16)
    assert source.save(str(photo), 'JPEG', 100)
    data = photo.read_bytes()
    # EXIF orientation 6 rotates the stored landscape image clockwise.
    exif = bytes.fromhex(
        'ffe1002245786966000049492a0008000000010012010300010000000600000000000000'
    )
    data = data[:2] + exif + data[2:]
    photo.write_bytes(data)
    document = loads(show.read_text())
    asset = document['body']['assets'][0]
    asset['location']['path'] = photo.name
    asset['encoding'] = 'jpeg'
    asset['content'] = {'byte_length': len(data), 'sha256': sha256(data).hexdigest()}
    item = document['body']['items'][0]
    item['crop'] = {'x': 0, 'y': 0, 'width': 1, 'height': 0.5}
    item['rotation'] = 0
    show.write_text(dumps(document))
    with closing(prepare_show(show, Event())) as prepared:
        images = prepared.images
    upright_crop = images['one']
    assert (upright_crop.width(), upright_crop.height()) == (16, 16)
    assert upright_crop.pixelColor(8, 8).red() > 200


def test_installed_check_command_validates_a_package(show: Path) -> None:
    executable = which('slyde')
    assert executable is not None
    result = run(
        [executable, 'check', str(show)], capture_output=True, text=True, timeout=30
    )
    assert result.returncode == 0, result.stderr
    assert '3 still images verified' in result.stdout
    show.with_name('photo.png').unlink()
    result = run(
        [executable, 'check', str(show)], capture_output=True, text=True, timeout=30
    )
    assert result.returncode == 1
    assert 'one (asset photo)' in result.stderr


@pytest.fixture
def video_show(show: Path) -> Path:
    document = loads(show.read_text())
    body = document['body']
    fixture = Path(__file__).parent / 'fixtures' / 'probe.mp4'
    data = fixture.read_bytes()
    show.with_name('clip.mp4').write_bytes(data)
    body['assets'].append(
        {
            'name': 'clip',
            'encoding': 'mp4',
            'location': {'kind': 'relative_file', 'path': 'clip.mp4'},
            'content': {'byte_length': len(data), 'sha256': sha256(data).hexdigest()},
        }
    )
    for slide, start in zip(body['items'][:2], (1, 4), strict=True):
        slide.update(
            asset='clip',
            visual_kind='video',
            source_start=start,
            source_end=start + 14,
            duration=14,
        )
    body['transitions'] = [
        {'outgoing': 'one', 'incoming': 'two', 'kind': 'crossfade', 'duration': 7}
    ]
    show.write_text(dumps(document))
    return show


def test_installed_check_verifies_video_source_ranges(video_show: Path) -> None:
    executable = which('slyde')
    assert executable is not None
    result = run(
        [executable, 'check', str(video_show)],
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert result.returncode == 0, result.stderr
    assert '2 video slides verified' in result.stdout
    document = loads(video_show.read_text())
    document['body']['items'][1].update(source_start=8, source_end=22)
    video_show.write_text(dumps(document))
    result = run(
        [executable, 'check', str(video_show)],
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert result.returncode == 1
    assert 'two (asset clip): Declared source range exceeds' in result.stderr


@pytest.fixture
def captioned_show(show: Path) -> Path:
    document = loads(show.read_text())
    body = document['body']
    data = (
        b'\xef\xbb\xbfWEBVTT\r\n\r\nNOTE test cue\r\n\r\n'
        b'phrase\r\n00:00.035 --> 00:00.190\r\nBonjour &amp; salut\r\n'
    )
    show.with_name('captions.vtt').write_bytes(data)
    body['assets'].append(
        {
            'name': 'captions',
            'encoding': 'webvtt',
            'location': {'kind': 'relative_file', 'path': 'captions.vtt'},
            'content': {'byte_length': len(data), 'sha256': sha256(data).hexdigest()},
        }
    )
    body['captions'] = [
        {
            'language': 'en',
            'captions': [{'start': 0, 'end': 2, 'language': 'en', 'text': 'Hello'}],
        },
        {'language': 'fr', 'asset': 'captions', 'offset': 1},
    ]
    show.write_text(dumps(document))
    return show


def test_webvtt_caption_offsets_keep_exact_source_times(captioned_show: Path) -> None:
    with closing(prepare_show(captioned_show, Event())) as prepared:
        _, track = prepared.captions
        assert track.at(Fraction(134_999)) == ('', 135_000)
        assert track.at(Fraction(135_000)) == ('Bonjour & salut', 290_000)
        assert track.at(Fraction(290_000)) == ('', None)

    caption_file = captioned_show.with_name('captions.vtt')
    data = caption_file.read_bytes().replace(b'00:00.190', b'00:00.190 line:10')
    caption_file.write_bytes(data)
    document = loads(captioned_show.read_text())
    document['body']['assets'][-1]['content'] = {
        'byte_length': len(data),
        'sha256': sha256(data).hexdigest(),
    }
    captioned_show.write_text(dumps(document))
    with pytest.raises(ValueError, match=r'Caption track fr.*plain-text timed cue'):
        prepare_show(captioned_show, Event())


def test_window_plays_overlapping_video_from_leased_bytes(
    video_show: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv('QT_QPA_PLATFORM', 'offscreen')
    app = QApplication([])
    window = Window()
    window.settings = QSettings(
        str(video_show.with_name('preferences.ini')), QSettings.Format.IniFormat
    )

    def await_condition(ready: Callable[[], bool]) -> None:
        deadline = monotonic() + 8
        while not ready() and monotonic() < deadline:
            app.processEvents()
            sleep(0.01)
        assert ready(), window.status.text()

    try:
        window.show()
        window.load(video_show)
        await_condition(lambda: window.player is not None)
        assert window.prepared is not None
        snapshot = window.prepared.videos['one'].path
        assert snapshot == window.prepared.videos['two'].path
        video_show.with_name('clip.mp4').write_bytes(b'changed after preparation')

        actions = {a.text(): a for a in window.menuBar().actions()[0].menu().actions()}
        actions['Play'].trigger()
        await_condition(
            lambda: (
                window.surface.transition is not None
                and len(window.decoders) == 2
                and all(d.image is not None for d in window.decoders.values())
            )
        )
        assert window.decoders['one'].player.position() > 200
        assert window.decoders['two'].player.position() >= 400
        actions['Hold'].trigger()
        await_condition(
            lambda: all(not d.player.isPlaying() for d in window.decoders.values())
        )
        assert window.player is not None
        assert window.player.playback is not None and window.player.playback.held
        assert window.surface.transition is not None
        actions['Next'].trigger()
        await_condition(
            lambda: not window.decoders and window.surface.accessibleName() == 'Third'
        )
        assert window.surface.transition is None
        assert snapshot.is_file()
    finally:
        window.close()
        app.shutdown()
    assert not snapshot.exists()


def test_window_prepares_without_output_until_play(
    captioned_show: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    show = captioned_show
    monkeypatch.setenv('QT_QPA_PLATFORM', 'offscreen')
    app = QApplication([])
    window = Window()
    report = show.with_name('run.json')
    window.run_output = report
    window.settings = QSettings(
        str(show.with_name('preferences.ini')), QSettings.Format.IniFormat
    )
    try:
        window.show()
        mime = QMimeData()
        mime.setUrls([QUrl.fromLocalFile(str(show))])
        enter = QDragEnterEvent(
            QPointF(),
            Qt.DropAction.CopyAction,
            mime,
            Qt.MouseButton.LeftButton,
            Qt.KeyboardModifier.NoModifier,
        )
        QApplication.sendEvent(window, enter)
        assert enter.isAccepted()
        drop = QDropEvent(
            QPointF(),
            Qt.DropAction.CopyAction,
            mime,
            Qt.MouseButton.LeftButton,
            Qt.KeyboardModifier.NoModifier,
        )
        QApplication.sendEvent(window, drop)
        assert drop.isAccepted()
        replaced = window.preparation
        assert replaced is not None
        window.load(show)
        assert replaced.ready() and replaced.directory is None
        deadline = monotonic() + 10
        while window.preparing and monotonic() < deadline:
            app.processEvents()
            sleep(0.01)
        assert window.player is not None, window.status.text()
        window.player = Player(window.player.score, Clock())
        assert window.settings.value('recent') == [str(show)]
        assert window.surface.image is None
        assert window.next_surface.accessibleName() == 'Second'
        actions = {a.text(): a for a in window.menuBar().actions()[0].menu().actions()}
        window.displays.setCurrentIndex(1)
        actions['Fullscreen'].trigger()
        assert window.audience.isFullScreen()
        assert not window.isFullScreen()
        assert window.audience.image is None
        actions['Play'].trigger()
        assert window.audience.caption == 'Hello'
        captioned = window.audience.grab().toImage()
        assert any(
            captioned.pixelColor(x, y).red() > 230
            and captioned.pixelColor(x, y).green() > 230
            and captioned.pixelColor(x, y).blue() > 230
            for x in range(captioned.width() // 3, 2 * captioned.width() // 3, 2)
            for y in range(3 * captioned.height() // 4, captioned.height(), 2)
        )
        assert window.surface.grab().toImage().pixelColor(
            window.surface.width() // 2, window.surface.height() // 2
        ) == QColor('blue')
        actions['Next'].trigger()
        assert window.surface.accessibleName() == 'Second'
        assert window.audience.image is window.surface.image
        assert window.audience.caption == ''
        window.caption_tracks.setCurrentIndex(2)
        window.caption_tracks.activated.emit(2)
        assert window.audience.caption == 'Bonjour & salut'
        actions['Blackout'].trigger()
        assert window.audience.grab().toImage().pixelColor(0, 0) == QColor('black')
        app.screenRemoved.emit(app.screens()[0])
        assert not window.audience.isVisible()
        assert window.player.state == State.paused
        assert 'Audience display disconnected' in window.status.text()
        actions['Stop'].trigger()
        assert window.player.state == State.ready
        assert window.surface.image is None
        exported = loads(report.read_text())
        assert exported['termination'] == 'stopped'
        observations = exported['observations']
        assert any(
            e['action'] == 'painted' and e['items'] == ['one'] for e in observations
        )
        assert any(e['action'] == 'blackout' and e['enabled'] for e in observations)
        assert [e['ordinal'] for e in observations] == list(range(len(observations)))
        assert exported['logical']['events'][-1]['item'] == 'two'

        surface = Surface()
        surface.resize(16, 8)
        red = QImage(16, 8, QImage.Format.Format_RGB32)
        blue = QImage(16, 8, QImage.Format.Format_RGB32)
        red.fill(QColor('red'))
        blue.fill(QColor('blue'))
        surface.image = blue
        surface.transition = (red, Fit.contain, 'crossfade', 0.5)
        mixed = surface.grab().toImage().pixelColor(8, 4)
        assert 126 <= mixed.red() <= 129
        assert 126 <= mixed.blue() <= 129
        surface.transition = (red, Fit.contain, 'wipe', 0.5)
        wiped = surface.grab().toImage()
        assert wiped.pixelColor(2, 4) == QColor('blue')
        assert wiped.pixelColor(14, 4) == QColor('red')
        surface.close()
    finally:
        window.close()
        app.shutdown()


def test_failed_asset_preflight_includes_the_affected_slide(show: Path) -> None:
    show.with_name('photo.png').unlink()
    with pytest.raises(ValueError, match=r'one \(asset photo\)'):
        prepare_show(show, Event())


def test_late_wake_keeps_uFor_deadline_and_manual_item_waits(show: Path) -> None:
    clock = Clock()
    player = Player(read_show(show), clock)
    player.play()
    assert player.delay_ms() == 300
    clock.nanoseconds = 900_000_000
    player.wake()
    assert player.playback is not None
    assert player.playback.item == 'two'
    assert player.playback.run.events[-1].tick == 2
    assert player.delay_ms() is None
    player.move(PlaybackAction.next)
    assert player.playback is not None
    assert player.playback.deadline == 11


def test_next_takes_priority_over_automatic_advance_at_the_same_tick(
    show: Path,
) -> None:
    clock = Clock()
    player = Player(read_show(show), clock)
    player.play()
    clock.nanoseconds = 200_000_000
    player.wake()
    player.move(PlaybackAction.next)
    assert player.playback is not None
    assert player.playback.item == 'two'
    assert player.playback.run.events[-2].detail == 'next'


def test_pause_freezes_clock_and_hold_preserves_the_remaining_duration(
    show: Path,
) -> None:
    clock = Clock()
    player = Player(read_show(show), clock)
    player.play()
    clock.nanoseconds = 100_000_000
    player.toggle_pause()
    clock.nanoseconds = 1_000_000_000
    assert player.state == State.paused
    assert player.tick == 1
    player.move(PlaybackAction.hold)
    player.toggle_pause()
    assert player.delay_ms() is None
    clock.nanoseconds = 1_400_000_000
    player.move(PlaybackAction.hold)
    assert player.playback is not None
    assert player.playback.deadline == 6


def test_timed_transition_progresses_between_ticks_and_cue_cuts(show: Path) -> None:
    document = loads(show.read_text())
    items = document['body']['items']
    items[0]['duration'] = 10
    items[1].update(advance='cue', cue='go', duration=8)
    document['body']['transitions'] = [
        {'outgoing': 'one', 'incoming': 'two', 'kind': 'crossfade', 'duration': 4}
    ]
    show.write_text(dumps(document))
    clock = Clock()
    player = Player(read_show(show), clock)
    player.play()
    clock.nanoseconds = 650_000_000
    player.wake()
    assert player.transition_progress is None
    clock.nanoseconds = 750_000_000
    player.wake()
    assert player.transition_progress == 0.375
    assert player.delay_ms() == 16
    player.move(PlaybackAction.cue, 'go')
    assert player.playback is not None
    assert player.playback.item == 'three'
    assert player.transition_progress is None


def test_waiting_for_visual_keeps_the_slide_from_expiring(show: Path) -> None:
    clock = Clock()
    player = Player(read_show(show), clock)
    player.play()
    assert player.wait_for_visual(True)
    clock.nanoseconds = 2_000_000_000
    player.wake()
    assert player.state == State.buffering
    assert player.tick == 0
    assert player.playback is not None and player.playback.item == 'one'
    assert player.wait_for_visual(False)
    clock.nanoseconds = 2_300_000_000
    player.wake()
    assert player.playback is not None and player.playback.item == 'two'
