"""Bounded host observations and atomic publication of a slyde run."""

from collections.abc import Callable
from hashlib import sha256
from json import dump
from pathlib import Path
from time import monotonic_ns, time_ns

from reccy.runtime.files import atomic_output, write_record
from ufor.assets import ContentIdentity
from ufor.contribution import Contribution, ContributionFile, PlaybackSegment
from ufor.observations import PlaybackObservation
from ufor.slideshow import SlideshowRun, SlideshowScore
from ufor.time import ClockObservation, Position, Rate, Timebase

from .assets import read_show_source

MAX_OBSERVATIONS = 100_000


class RunReport:
    def __init__(
        self,
        score: SlideshowScore,
        source: Path,
        clock: Callable[[], int] = monotonic_ns,
        wall_clock: Callable[[], int] = time_ns,
    ) -> None:
        self.source = source.resolve()
        self.score = score
        self.digest = sha256(score.model_dump_json().encode('utf-8')).hexdigest()
        self.events: list[dict[str, object]] = []
        self.dropped = 0
        self.termination: str | None = None
        self.logical: SlideshowRun | None = None
        self._clock = clock
        before = wall_clock()
        self._started = clock()
        after = wall_clock()
        self.origin = (before + after) // 2
        self.uncertainty = abs(after - before)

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
        event = PlaybackObservation(
            tick=tick,
            ordinal=len(self.events),
            playback_tick=playback_tick,
            action=action,
        )
        self.events.append(event.model_dump() | facts)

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
        sidecar = target.with_name(target.name + '.contribution.json')
        if self.termination is not None and sidecar.resolve() == self.source:
            raise ValueError('Contribution must be separate from the source score')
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
        with atomic_output(target, sync=True) as temporary:
            with temporary.open('w', encoding='utf-8') as file:
                dump(document, file, ensure_ascii=False, indent=2)
                file.write('\n')
        if self.termination is not None:
            try:
                if sidecar.exists():
                    previous = Contribution.model_validate_json(sidecar.read_bytes())
                    if previous.host != 'slyde' or not any(
                        f.role == 'observation' and f.path == target.name
                        for f in previous.files
                    ):
                        raise ValueError(f'Unrelated contribution at {sidecar}')
                write_record(sidecar, self._contribution(target))
            except (OSError, ValueError) as error:
                raise ValueError(f'Run saved, contribution failed: {error}') from error

    def _contribution(self, target: Path) -> Contribution:
        files = [
            ContributionFile(
                role='observation',
                path=target.name,
                content=_identity(target.read_bytes()),
            )
        ]
        external = []
        root = target.parent.resolve()
        if self.source.is_relative_to(root) and self.source.is_file():
            score, raw = read_show_source(self.source)
            if score == self.score:
                files.append(
                    ContributionFile(
                        role='score',
                        path=self.source.relative_to(root).as_posix(),
                        content=_identity(raw),
                    )
                )
            else:
                external.append('Source score changed since playback')
        else:
            external.append('Source score unavailable below report directory')

        session = Timebase(name='unix_ns', rate=Rate(numerator=1_000_000_000))
        segment = PlaybackSegment(
            timebase=self.score.timebase,
            session_timebase=session,
            anchor=ClockObservation(
                source=Position(timebase=self.score.timebase.name, tick=0),
                session=Position(timebase=session.name, tick=self.origin),
                timing_source='system wall clock at run start',
                uncertainty_ticks=self.uncertainty,
            ),
            events=[
                PlaybackObservation.model_validate(e, extra='ignore')
                for e in self.events
            ],
        )
        return Contribution(
            version=1,
            host='slyde',
            run=str(self.origin),
            files=files,
            external=external,
            playback=[segment],
        )


def _identity(data: bytes) -> ContentIdentity:
    return ContentIdentity(byte_length=len(data), sha256=sha256(data).hexdigest())
