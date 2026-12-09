"""Check the admitted Qt video profile against decoded stream metadata."""

from PySide6.QtCore import QSize
from PySide6.QtMultimedia import QMediaFormat, QMediaMetaData, QMediaPlayer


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
