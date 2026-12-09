"""Bounded host observations and atomic publication of a slyde run."""

from collections.abc import Callable
from hashlib import sha256
from json import dump
from os import fsync
from pathlib import Path
from tempfile import NamedTemporaryFile
from time import monotonic_ns

from ufor.slideshow import SlideshowRun, SlideshowScore

MAX_OBSERVATIONS = 100_000


class RunReport:
    def __init__(
        self,
        score: SlideshowScore,
        source: Path,
        clock: Callable[[], int] = monotonic_ns,
    ) -> None:
        self.source = source.resolve()
        self.score = score
        self.digest = sha256(score.model_dump_json().encode('utf-8')).hexdigest()
        self.events: list[dict[str, object]] = []
        self.dropped = 0
        self.termination: str | None = None
        self.logical: SlideshowRun | None = None
        self._clock = clock
        self._started = clock()

    def record(self, action: str, playback_tick: int, **facts: object) -> None:
        if self.termination is not None:
            return
        if len(self.events) >= MAX_OBSERVATIONS:
            self.dropped += 1
            return
        rate = self.score.timebase.rate
        tick = (
            (self._clock() - self._started)
            * rate.numerator
            // (rate.denominator * 1_000_000_000)
        )
        self.events.append(
            {
                'tick': tick,
                'ordinal': len(self.events),
                'playback_tick': playback_tick,
                'action': action,
                **facts,
            }
        )

    def finish(
        self, reason: str, playback_tick: int, logical: SlideshowRun | None
    ) -> None:
        self.record('end', playback_tick, reason=reason)
        self.termination = reason
        self.logical = logical

    def save(self, target: Path, logical: SlideshowRun | None = None) -> None:
        if target.resolve() == self.source or (
            target.exists() and self.source.exists() and target.samefile(self.source)
        ):
            raise ValueError('Run output must be separate from the source score')
        document = {
            'format': 'slyde-run',
            'version': 1,
            'score': self.score.name,
            'score_model_sha256': self.digest,
            'timebase': self.score.timebase.model_dump(mode='json'),
            'termination': self.termination,
            'dropped_observations': self.dropped,
            'logical': (self.logical or logical or SlideshowRun()).model_dump(
                mode='json', exclude_none=True
            ),
            'observations': self.events,
        }
        temporary = None
        try:
            with NamedTemporaryFile(
                'w',
                dir=target.parent,
                prefix='.slyde-run-',
                encoding='utf-8',
                delete=False,
            ) as file:
                temporary = Path(file.name)
                dump(document, file, ensure_ascii=False, indent=2)
                file.write('\n')
                file.flush()
                fsync(file.fileno())
            temporary.replace(target)
        finally:
            if temporary is not None:
                temporary.unlink(missing_ok=True)
