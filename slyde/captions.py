"""Prepare sealed inline and plain-text WebVTT caption tracks."""

from bisect import bisect_right
from dataclasses import dataclass
from fractions import Fraction
from html import unescape
from pathlib import Path
from re import compile, split

from reccy.runtime.assets import AssetCacheError, MediaKind
from ufor.slideshow import SlideshowScore

from .assets import verified_asset_path

MAX_CAPTION_BYTES = 1024**2
MAX_CAPTION_CUES = 10_000
STAMP = r'(?:[0-9]{2,9}:)?[0-5][0-9]:[0-5][0-9]\.[0-9]{3}'
TIMING = compile(rf'({STAMP})[ \t]+-->[ \t]+({STAMP})[ \t]*')


@dataclass(frozen=True)
class CaptionCue:
    start_us: Fraction
    end_us: Fraction
    text: str


@dataclass(frozen=True)
class Captions:
    language: str
    cues: tuple[CaptionCue, ...]

    def at(self, position: Fraction) -> tuple[str, Fraction | None]:
        next_index = bisect_right(self.cues, position, key=lambda x: x.start_us)
        if next_index and position < self.cues[next_index - 1].end_us:
            cue = self.cues[next_index - 1]
            return cue.text, cue.end_us
        boundary = (
            self.cues[next_index].start_us if next_index < len(self.cues) else None
        )
        return '', boundary


def prepare_captions(
    root: Path, score: SlideshowScore, *, scratch: Path | None = None
) -> list[Captions]:
    assets = {a.name: a for a in score.body.assets}
    rate = score.timebase.rate
    tick_us = Fraction(rate.denominator * 1_000_000, rate.numerator)
    tracks = []
    cue_count = 0
    for track in score.body.captions:
        offset = track.offset * tick_us
        try:
            if track.asset is None:
                cues = [
                    CaptionCue(
                        c.start * tick_us + offset,
                        c.end * tick_us + offset,
                        f'{c.speaker}: {c.text}' if c.speaker else c.text,
                    )
                    for c in track.captions
                ]
            else:
                asset = assets[track.asset]
                if asset.encoding.lower() not in ('vtt', 'webvtt'):
                    raise ValueError(f'{asset.name}: caption encoding must be WebVTT')
                with verified_asset_path(
                    root, asset, MAX_CAPTION_BYTES, MediaKind.other, scratch=scratch
                ) as path:
                    cues = _webvtt(path.read_text(encoding='utf-8-sig'), offset)
            cue_count += len(cues)
            if cue_count > MAX_CAPTION_CUES:
                raise ValueError('Show exceeds the 10,000-caption limit')
        except (OSError, ValueError, AssetCacheError) as error:
            location = f' (asset {track.asset})' if track.asset is not None else ''
            raise ValueError(
                f'Caption track {track.language}{location}: {error}'
            ) from error
        tracks.append(Captions(track.language, tuple(cues)))
    return tracks


def _webvtt(text: str, offset: Fraction) -> list[CaptionCue]:
    header, *blocks = split(r'\n[ \t]*\n(?:[ \t]*\n)*', text.rstrip('\n'))
    first = header.split('\n', 1)[0].rstrip(' \t')
    if (
        first != 'WEBVTT'
        and not first.startswith(('WEBVTT ', 'WEBVTT\t'))
        or '\n' in header
        or '-->' in first
    ):
        raise ValueError('Expected a WebVTT header followed by a blank line')
    cues = []
    for index, block in enumerate(blocks, 1):
        first, *lines = block.split('\n')
        if first == 'NOTE' or first.startswith(('NOTE ', 'NOTE\t')):
            continue
        if '-->' not in first and lines:
            first, *lines = lines
        timing = TIMING.fullmatch(first)
        payload = '\n'.join(lines)
        if timing is None or not payload.strip() or '<' in payload or '-->' in payload:
            raise ValueError(f'WebVTT block {index} must be a plain-text timed cue')
        start, end = (_timestamp_us(t) + offset for t in timing.groups())
        if start >= end or (cues and cues[-1].end_us > start):
            raise ValueError(
                f'WebVTT block {index} has an invalid or overlapping interval'
            )
        cues.append(CaptionCue(start, end, unescape(payload)))
        if len(cues) > MAX_CAPTION_CUES:
            raise ValueError('WebVTT track exceeds the 10,000-caption limit')
    if not cues:
        raise ValueError('WebVTT track contains no captions')
    return cues


def _timestamp_us(timestamp: str) -> int:
    whole, milliseconds = timestamp.split('.')
    seconds = 0
    for field in whole.split(':'):
        seconds = seconds * 60 + int(field)
    return seconds * 1_000_000 + int(milliseconds) * 1000
