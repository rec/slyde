"""Inspect uncompressed PCM accompaniment sources."""

import wave
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class PCMSource:
    path: Path
    rate: int
    channels: int
    byte_width: int
    frames: int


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
