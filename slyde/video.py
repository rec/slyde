"""Validate, seek, and present verified local video with Qt."""

from collections.abc import Callable
from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path
from threading import Event

from PySide6.QtCore import QEventLoop, QObject, QSize, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QImage, QTransform
from PySide6.QtMultimedia import (
    QMediaFormat,
    QMediaMetaData,
    QMediaPlayer,
    QVideoFrame,
    QVideoSink,
)

LOAD_TIMEOUT_MS = 5_000
SYNC_TOLERANCE_MS = 120
END_PROBE_LEAD_US = 150_000


@dataclass(frozen=True)
class VideoSource:
    path: Path
    start_us: Fraction
    end_us: Fraction


class VideoDecoder(QObject):
    """Keep the last in-range frame for one active or preloaded slide."""

    frame_ready = Signal()
    failed = Signal(str)

    def __init__(self, source: VideoSource, parent: QObject) -> None:
        super().__init__(parent)
        self.source = source
        self.image: QImage | None = None
        self.frame_start_us: int | None = None
        self.target_ms = int(source.start_us // 1000)
        self.running = False
        self.loaded = False
        self.last_frame_end = Fraction(-1)
        self.player = QMediaPlayer(self)
        self.sink = QVideoSink(self)
        self.player.setVideoSink(self.sink)
        self.sink.videoFrameChanged.connect(self._receive_frame)
        self.player.mediaStatusChanged.connect(self._status_changed)
        self.player.errorOccurred.connect(self._report_error)
        self.load_timer = QTimer(self)
        self.load_timer.setSingleShot(True)
        self.load_timer.timeout.connect(self._timeout)

    def open(self) -> None:
        self.load_timer.start(LOAD_TIMEOUT_MS)
        self.player.setSource(QUrl.fromLocalFile(str(self.source.path)))

    def synchronize(self, local_us: Fraction, running: bool) -> None:
        source_us = self.source.start_us + local_us
        self.target_ms = min(
            int(source_us // 1000), int((self.source.end_us - 1) // 1000)
        )
        self.target_ms = max(self.target_ms, int(self.source.start_us // 1000))
        running = running and source_us < self.source.end_us
        if self.loaded:
            if not running and self.running:
                self.player.pause()
            if source_us < self.source.end_us and (
                abs(self.target_ms - self.player.position()) > SYNC_TOLERANCE_MS
            ):
                self.player.setPosition(self.target_ms)
            if running and not self.running:
                self.player.play()
        self.running = running

    def close(self) -> None:
        self.load_timer.stop()
        self.sink.videoFrameChanged.disconnect(self._receive_frame)
        self.player.mediaStatusChanged.disconnect(self._status_changed)
        self.player.errorOccurred.disconnect(self._report_error)
        self.player.stop()
        self.player.setSource(QUrl())
        self.deleteLater()

    def _status_changed(self, status: QMediaPlayer.MediaStatus) -> None:
        if status == QMediaPlayer.MediaStatus.LoadedMedia and not self.loaded:
            self.loaded = True
            self.player.setActiveAudioTrack(-1)
            self.player.setActiveSubtitleTrack(-1)
            self.player.setPosition(self.target_ms)
            self.player.play()
        elif status == QMediaPlayer.MediaStatus.EndOfMedia:
            if self.last_frame_end < self.source.end_us:
                self.failed.emit('Video ended before the declared source range')

    def _report_error(self, error: QMediaPlayer.Error, message: str) -> None:
        self.failed.emit(message or error.name)

    def _timeout(self) -> None:
        self.failed.emit('Video did not deliver an in-range frame before the deadline')

    def _receive_frame(self, frame: QVideoFrame) -> None:
        if not frame_in_range(frame, self.source):
            return
        image = frame_image(frame)
        if image.isNull():
            self.failed.emit('Could not decode an in-range video frame')
            return
        self.last_frame_end = max(self.last_frame_end, frame.endTime())
        self.image = image
        self.frame_start_us = frame.startTime()
        self.load_timer.stop()
        if not self.running:
            self.player.pause()
        self.frame_ready.emit()


def prepare_video(source: VideoSource, cancelled: Event) -> QImage:
    """Verify both ends of the authored range and return its first frame."""
    player = QMediaPlayer()
    sink = QVideoSink()
    player.setVideoSink(sink)
    last_frame: QVideoFrame | None = None

    def receive(frame: QVideoFrame) -> None:
        nonlocal last_frame
        if frame_in_range(frame, source):
            last_frame = frame

    sink.videoFrameChanged.connect(receive)
    try:
        player.setSource(QUrl.fromLocalFile(str(source.path)))
        _wait_for(
            player,
            lambda: player.mediaStatus() == QMediaPlayer.MediaStatus.LoadedMedia,
            cancelled,
            'video metadata',
        )
        # Container duration is measured in whole milliseconds. Check coverage
        # of the authored boundary with decoded frame timestamps below.
        if source.end_us >= (video_duration_ms(player) + 1) * 1000:
            raise ValueError('Declared source range exceeds the decoded video duration')
        player.setActiveAudioTrack(-1)
        player.setActiveSubtitleTrack(-1)
        player.setPosition(int(source.start_us // 1000))
        player.play()
        _wait_for(
            player, lambda: last_frame is not None, cancelled, 'first video frame'
        )
        assert last_frame is not None
        image = frame_image(last_frame)
        if image.isNull():
            raise ValueError('Could not decode the first in-range video frame')
        if last_frame.endTime() < source.end_us:
            near_end = max(source.start_us, source.end_us - END_PROBE_LEAD_US)
            player.setPosition(int(near_end // 1000))
            _wait_for(
                player,
                lambda: (
                    last_frame is not None and last_frame.endTime() >= source.end_us
                ),
                cancelled,
                'video coverage through the end of the declared source range',
            )
        return image
    finally:
        player.stop()
        player.setSource(QUrl())


def frame_in_range(frame: QVideoFrame, source: VideoSource) -> bool:
    return (
        frame.isValid()
        and 0 <= frame.startTime() < source.end_us
        and frame.endTime() > source.start_us
    )


def frame_image(frame: QVideoFrame) -> QImage:
    image = frame.toImage()
    surface = frame.surfaceFormat()
    for rotation, mirrored in (
        (surface.rotation(), surface.isMirrored()),
        (frame.rotation(), frame.mirrored()),
    ):
        if rotation.value:
            image = image.transformed(QTransform().rotate(rotation.value))
        if mirrored:
            image = image.flipped(Qt.Orientation.Horizontal)
    return image


def video_duration_ms(player: QMediaPlayer) -> int:
    """Return the duration of a loaded, seekable MP4/H.264 source."""
    key = QMediaMetaData.Key
    container = player.metaData().value(key.FileFormat)
    if container != QMediaFormat.FileFormat.MPEG4:
        raise ValueError(f'Expected an MP4 container, detected {container}')
    tracks = player.videoTracks()
    if len(tracks) != 1:
        raise ValueError('MP4 playback requires exactly one video track')
    codec = tracks[0].value(key.VideoCodec)
    if codec != QMediaFormat.VideoCodec.H264:
        raise ValueError(f'Expected H.264 video, detected {codec}')
    size = tracks[0].value(key.Resolution)
    fps = tracks[0].value(key.VideoFrameRate)
    if (
        not isinstance(size, QSize)
        or not size.isValid()
        or not 1 <= min(size.width(), size.height()) <= 1080
        or max(size.width(), size.height()) > 1920
    ):
        raise ValueError('H.264 video exceeds the 1920 × 1080 profile')
    if not isinstance(fps, (float, int)) or not 0 < fps <= 60:
        raise ValueError('H.264 video requires a declared frame rate of at most 60 fps')
    duration = player.duration()
    if duration <= 0 or not player.isSeekable():
        raise ValueError('H.264 video must have a finite duration and support seeking')
    return duration


def _wait_for(
    player: QMediaPlayer, ready: Callable[[], bool], cancelled: Event, label: str
) -> None:
    loop = QEventLoop()
    timeout = QTimer()
    timeout.setSingleShot(True)
    timeout.timeout.connect(loop.quit)
    poll = QTimer()

    def check() -> None:
        if (
            ready()
            or cancelled.is_set()
            or player.error() != QMediaPlayer.Error.NoError
            or player.mediaStatus() == QMediaPlayer.MediaStatus.EndOfMedia
        ):
            loop.quit()

    poll.timeout.connect(check)
    poll.start(10)
    timeout.start(LOAD_TIMEOUT_MS)
    try:
        if not ready() and not cancelled.is_set():
            loop.exec()
    finally:
        poll.stop()
        poll.timeout.disconnect(check)
        timeout.stop()
    if cancelled.is_set():
        raise ValueError('Show preparation cancelled')
    if player.error() != QMediaPlayer.Error.NoError:
        raise ValueError(player.errorString())
    if not ready():
        if player.mediaStatus() == QMediaPlayer.MediaStatus.EndOfMedia:
            raise ValueError(f'Video ended before {label}')
        raise ValueError(f'Timed out waiting for {label}')
