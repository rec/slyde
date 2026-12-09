"""Prepare and play uncompressed PCM accompaniment."""

import sys
import wave
from dataclasses import dataclass
from fractions import Fraction
from math import ceil
from pathlib import Path
from typing import TYPE_CHECKING

from PySide6.QtCore import QIODevice
from PySide6.QtMultimedia import QAudioDevice, QAudioFormat, QAudioSink, QtAudio

if TYPE_CHECKING:
    from .player import AudioPosition

BUFFER_MS = 100
RESYNC_US = 150_000


@dataclass(frozen=True)
class PCMSource:
    path: Path
    rate: int
    channels: int
    byte_width: int
    frames: int


@dataclass(frozen=True)
class AccompanimentSource:
    pcm: PCMSource
    first_frame: int
    end_frame: int

    @property
    def length_us(self) -> Fraction:
        return Fraction((self.end_frame - self.first_frame) * 1_000_000, self.pcm.rate)


class AudioOutput:
    """Feed a bounded Qt output buffer from the GUI thread."""

    def __init__(self, source: AccompanimentSource, device: QAudioDevice) -> None:
        pcm = source.pcm
        audio_format = QAudioFormat()
        audio_format.setSampleRate(pcm.rate)
        audio_format.setChannelCount(pcm.channels)
        sample_format = {
            1: QAudioFormat.SampleFormat.UInt8,
            2: QAudioFormat.SampleFormat.Int16,
            3: QAudioFormat.SampleFormat.Int32,
            4: QAudioFormat.SampleFormat.Int32,
        }[pcm.byte_width]
        audio_format.setSampleFormat(sample_format)
        if not device.isFormatSupported(audio_format):
            raise ValueError(f'{device.description()} does not support this PCM format')
        self.source = source
        self.sink = QAudioSink(device, audio_format)
        self.frame_bytes = audio_format.bytesPerFrame()
        self.sink.setBufferSize(self.frame_bytes * max(1, pcm.rate * BUFFER_MS // 1000))
        self.reader = wave.open(str(pcm.path))
        self.stream: QIODevice | None = None
        self.origin = source.first_frame
        self.entry: int | None = None
        self.pending = b''
        self.started = False
        self.active_seen = False

    @property
    def position_us(self) -> Fraction | None:
        if self.stream is None:
            return None
        elapsed = Fraction(
            (self.origin - self.source.first_frame) * 1_000_000, self.source.pcm.rate
        )
        return min(elapsed + self.sink.processedUSecs(), self.source.length_us)

    @property
    def ended(self) -> bool:
        return (
            self.started
            and self.sink.state() == QtAudio.State.IdleState
            and not self.pending
            and self.reader.tell() == self.source.end_frame
        )

    def synchronize(self, position: 'AudioPosition') -> None:
        elapsed = position.time_us
        if elapsed < 0:
            if self.stream is not None:
                self._reset()
            return
        if self.stream is not None:
            self._check_output()
        seek = self.entry != position.seek_entry
        if elapsed >= self.source.length_us:
            if seek:
                self._reset()
            elif self.stream is not None and not self.ended:
                if position.running:
                    if self.sink.state() == QtAudio.State.SuspendedState:
                        self.sink.resume()
                    self._feed()
                elif self.sink.state() != QtAudio.State.SuspendedState:
                    self.sink.suspend()
            return
        frame = self.source.first_frame + int(
            elapsed * self.source.pcm.rate // 1_000_000
        )
        presented = self.position_us
        restart = presented is None or seek or abs(presented - elapsed) > RESYNC_US
        if not position.running:
            if seek:
                self._reset()
            elif (
                self.stream is not None
                and self.sink.state() != QtAudio.State.SuspendedState
            ):
                self.sink.suspend()
            return
        if restart:
            self._reset()
            self.origin = frame
            self.reader.setpos(frame)
            self.entry = position.seek_entry
            self.stream = self.sink.start()
            self._check_output()
            if self.stream is None:
                raise ValueError('Qt did not open the audio output')
        elif self.sink.state() == QtAudio.State.SuspendedState:
            self.sink.resume()
        self._feed()

    def close(self) -> None:
        self._reset()
        self.reader.close()

    def _reset(self) -> None:
        self.sink.reset()
        self.pending = b''
        self.stream = None
        self.started = False
        self.active_seen = False

    def _check_output(self) -> None:
        error = self.sink.error()
        if error != QtAudio.Error.NoError:
            raise ValueError(f'Audio output failed ({error.name})')
        state = self.sink.state()
        self.active_seen |= (
            state == QtAudio.State.ActiveState or self.sink.processedUSecs() > 0
        )
        if (
            self.active_seen
            and state == QtAudio.State.IdleState
            and (self.pending or self.reader.tell() < self.source.end_frame)
        ):
            raise ValueError('Audio output ran out of PCM data during playback')

    def _feed(self) -> None:
        stream = self.stream
        assert stream is not None
        available = min(
            self.sink.bytesFree(),
            self.frame_bytes * self.source.pcm.rate * BUFFER_MS // 1000,
        )
        if not self.pending:
            frames = min(
                available // self.frame_bytes,
                self.source.end_frame - self.reader.tell(),
            )
            if frames <= 0:
                return
            pcm = self.source.pcm
            data = self.reader.readframes(frames)
            if len(data) != frames * pcm.channels * pcm.byte_width:
                raise ValueError('WAV file ended before its verified PCM range')
            self.pending = _expand_pcm24(data) if pcm.byte_width == 3 else data
        written = stream.write(self.pending[:available])
        if written < 0:
            raise ValueError('Qt rejected a PCM write')
        self.pending = self.pending[written:]
        self.started |= written > 0


def inspect_pcm(path: Path) -> PCMSource:
    """Measure a local PCM WAV and verify that its declared frames exist."""
    try:
        with wave.open(str(path)) as stream:
            rate = stream.getframerate()
            channels = stream.getnchannels()
            byte_width = stream.getsampwidth()
            frames = stream.getnframes()
            if not 1 <= channels <= 2 or not 1 <= byte_width <= 4 or frames < 1:
                raise ValueError(
                    'Expected non-empty mono or stereo WAV with 8–32-bit PCM'
                )
            stream.setpos(frames - 1)
            if len(stream.readframes(1)) != channels * byte_width:
                raise ValueError('WAV file ends before its declared PCM frames')
    except (wave.Error, EOFError) as error:
        raise ValueError(f'Cannot decode PCM WAV: {error}') from error
    return PCMSource(path, rate, channels, byte_width, frames)


def prepare_pcm(
    path: Path, start_us: Fraction, end_us: Fraction
) -> AccompanimentSource:
    pcm = inspect_pcm(path)
    first = ceil(start_us * pcm.rate / 1_000_000)
    end = ceil(end_us * pcm.rate / 1_000_000)
    if not 0 <= first < end <= pcm.frames:
        raise ValueError('Declared source range must span PCM frames within the WAV')
    return AccompanimentSource(pcm, first, end)


def _expand_pcm24(data: bytes) -> bytes:
    # wave returns PCM samples in host byte order. Scale 24-bit values to
    # Qt's signed 32-bit format by appending an eight-bit zero at the low end.
    output = bytearray(len(data) // 3 * 4)
    first = 1 if sys.byteorder == 'little' else 0
    for channel_byte in range(3):
        output[first + channel_byte :: 4] = data[channel_byte::3]
    return bytes(output)
