"""Exercise the Qt media backend with known local fixtures."""

from collections.abc import Callable
from pathlib import Path

from PySide6.QtCore import QEventLoop, QTimer, QUrl
from PySide6.QtGui import QImageReader
from PySide6.QtMultimedia import (
    QAudioBuffer,
    QAudioBufferOutput,
    QMediaPlayer,
    QVideoFrame,
    QVideoSink,
)

from .audio import inspect_pcm
from .video import video_duration_ms
from .window import Surface


def check_backend(still: Path, video: Path, audio: Path) -> str:
    pcm = inspect_pcm(audio)
    if pcm.rate != 48_000 or pcm.frames < pcm.rate:
        raise ValueError('Audio probe requires at least one second of 48 kHz PCM')
    image = QImageReader(str(still)).read()
    if image.isNull():
        raise ValueError(f'Cannot decode probe image {still}')
    surface = Surface()
    surface.resize(image.size())
    surface.image = image
    rendered = surface.grab().toImage()
    surface.close()
    if rendered.isNull() or rendered.pixelColor(0, 0) != image.pixelColor(0, 0):
        raise ValueError('Qt offscreen presentation did not display the probe image')

    first, second, sound = (QMediaPlayer() for _ in range(3))
    first_sink, second_sink = QVideoSink(), QVideoSink()
    audio_sink = QAudioBufferOutput()
    first.setVideoSink(first_sink)
    second.setVideoSink(second_sink)
    sound.setAudioBufferOutput(audio_sink)
    sources = ((first, video), (second, video), (sound, audio))
    frames: dict[str, int] = {}
    audio_frames = 0
    loop = QEventLoop()
    timer = QTimer()
    timer.setInterval(10)

    def frame(name: str, sample: QVideoFrame, target: int) -> None:
        if sample.isValid() and sample.startTime() >= target:
            if not sample.toImage().isNull():
                frames.setdefault(name, sample.startTime())

    def count_audio(buffer: QAudioBuffer) -> None:
        nonlocal audio_frames
        if buffer.isValid() and buffer.format().sampleRate() == 48_000:
            audio_frames += buffer.frameCount()

    def wait_for(ready: Callable[[], bool], description: str) -> None:
        deadline = QTimer()
        deadline.setSingleShot(True)
        deadline.timeout.connect(loop.quit)

        def finish_if_ready() -> None:
            if ready() or any(
                p.error() != QMediaPlayer.Error.NoError for p, _ in sources
            ):
                loop.quit()

        timer.timeout.connect(finish_if_ready)
        timer.start()
        deadline.start(10_000)
        try:
            if not ready():
                loop.exec()
            for player, path in sources:
                if player.error() != QMediaPlayer.Error.NoError:
                    raise ValueError(f'{path.name}: {player.errorString()}')
            if not ready():
                raise ValueError(f'Qt multimedia probe timed out: {description}')
        finally:
            timer.stop()
            timer.timeout.disconnect(finish_if_ready)
            deadline.stop()

    first_sink.videoFrameChanged.connect(lambda sample: frame('first', sample, 600_000))
    second_sink.videoFrameChanged.connect(
        lambda sample: frame('second', sample, 1_200_000)
    )
    audio_sink.audioBufferReceived.connect(count_audio)
    try:
        for player, source in sources:
            player.setSource(QUrl.fromLocalFile(str(source.resolve(strict=True))))
        wait_for(
            lambda: all(p.duration() >= 1_800 and p.isSeekable() for p, _ in sources),
            'load and seek support',
        )
        video_duration_ms(first)
        video_duration_ms(second)
        first.setPosition(600)
        second.setPosition(1_200)
        for player, _ in sources:
            player.play()
        wait_for(
            lambda: len(frames) == 2 and audio_frames >= 48_000,
            'two independent video streams and one second of 48 kHz audio',
        )
        if not (
            600_000 <= frames['first'] < 800_000
            and 1_200_000 <= frames['second'] < 1_400_000
        ):
            raise ValueError(f'Video seek landed outside the probe tolerance: {frames}')
        return (
            f'{image.width()}×{image.height()} image, video frames at '
            f'{frames["first"]} and {frames["second"]} µs, '
            f'{audio_frames} audio frames at 48 kHz'
        )
    finally:
        for player, _ in sources:
            player.stop()
            player.setSource(QUrl())
