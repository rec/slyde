"""Clock and navigation for one prepared slideshow."""

from collections.abc import Callable
from dataclasses import dataclass
from enum import StrEnum, auto
from fractions import Fraction
from time import monotonic_ns

from ufor.slideshow import Advance, ManualAudioPolicy, SlideshowScore
from ufor.slideshow_playback import (
    PlaybackAction,
    PlaybackCommand,
    SlideshowPlayback,
    evaluate_slideshow,
)

NANOSECONDS = 1_000_000_000
MAX_COMMANDS = 10_000
ANIMATION_INTERVAL_MS = 16


class State(StrEnum):
    ready = auto()
    playing = auto()
    buffering = auto()
    paused = auto()
    finished = auto()
    failed = auto()
    closing = auto()


@dataclass(frozen=True)
class AudioPosition:
    time_us: Fraction
    seek_entry: int | None
    running: bool


class Player:
    def __init__(
        self, score: SlideshowScore, clock: Callable[[], int] = monotonic_ns
    ) -> None:
        self.score = score
        self.state = State.ready
        self.playback: SlideshowPlayback | None = None
        self._clock = clock
        self._started = 0
        self._elapsed = 0
        self._through = 0
        self._commands: list[PlaybackCommand] = []
        rate = score.timebase.rate
        self._tick_us = Fraction(rate.denominator * 1_000_000, rate.numerator)
        self._slides = {s.name: s for s in score.body.items}
        self._audio_shift: int | None = None
        self._wait_ticks = 0
        self._wait_from: int | None = None

    @property
    def tick(self) -> int:
        return int(self._exact_tick())

    @property
    def transition_progress(self) -> float | None:
        if self.playback is None or (transition := self.playback.transition) is None:
            return None
        elapsed = Fraction(transition.elapsed)
        if not self.playback.held:
            elapsed += max(0, self._exact_tick() - self._through)
        return float(min(elapsed / transition.duration, 1))

    def visual_time_us(self, item: str) -> Fraction | None:
        playback = self.playback
        if playback is None:
            return None
        if playback.item == item:
            tick = playback.local_tick
        elif playback.transition is not None and playback.transition.outgoing == item:
            tick = playback.transition.outgoing_tick
        else:
            return None
        if tick is None:
            return None
        return self._position_us(tick, playback)

    @property
    def score_time_us(self) -> Fraction | None:
        playback = self.playback
        if playback is None or playback.score_tick is None:
            return None
        return self._position_us(playback.score_tick, playback)

    @property
    def audio_position(self) -> AudioPosition | None:
        accompaniment = self.score.body.accompaniment
        if accompaniment is None or self.playback is None or self.playback.item is None:
            return None
        tick = self._exact_tick()
        waiting = self._wait_from is not None and tick >= self._wait_from
        elapsed_wait = (
            tick - self._wait_from if waiting and self._wait_from is not None else 0
        )
        elapsed = tick + (self._audio_shift or 0) - self._wait_ticks - elapsed_wait
        return AudioPosition(
            (elapsed - accompaniment.start) * self._tick_us,
            self._audio_shift,
            self.state == State.playing and not waiting,
        )

    def _position_us(self, tick: int, playback: SlideshowPlayback) -> Fraction:
        elapsed = Fraction(tick)
        if not playback.held and not playback.waiting:
            elapsed += max(0, self._exact_tick() - self._through)
        return elapsed * self._tick_us

    def play(self) -> None:
        if self.state in (State.ready, State.finished):
            self.stop()
            self._started = self._clock()
            self.state = State.playing
            self._evaluate(0)

    def stop(self) -> None:
        if self.state != State.closing:
            self.state = State.ready
            self._elapsed = 0
            self._through = 0
            self._commands.clear()
            self.playback = None
            self._audio_shift = None
            self._wait_ticks = 0
            self._wait_from = None

    def toggle_pause(self) -> None:
        if self.state == State.buffering:
            self.state = State.paused
        elif self.state == State.playing:
            self._elapsed = self._elapsed_ns()
            self.state = State.paused
            self._evaluate(self.tick)
        elif self.state == State.paused:
            self._started = self._clock()
            self.state = State.playing

    def wait_for_visual(self, waiting: bool) -> bool:
        if waiting and self.state == State.playing:
            self._elapsed = self._elapsed_ns()
            self.state = State.buffering
            return True
        if not waiting and self.state == State.buffering:
            self._started = self._clock()
            self.state = State.playing
            return True
        return False

    def move(self, action: PlaybackAction, cue: str | None = None) -> bool:
        if self.state not in (State.playing, State.paused, State.buffering):
            return False
        if len(self._commands) >= MAX_COMMANDS:
            raise ValueError('This run reached the navigation command limit')
        tick = self.tick
        self._commands.append(PlaybackCommand(action=action, tick=tick, cue=cue))
        self._evaluate(tick)
        return True

    def wake(self) -> None:
        if self.state == State.playing and self.playback is not None:
            through = self.tick
            # Keep an automatic deadline at the current tick open to commands.
            if self.playback.deadline is not None and through >= self.playback.deadline:
                through -= 1
            boundary = self.playback.next_boundary
            if boundary is not None and through >= boundary:
                self._evaluate(through)

    def delay_ms(self) -> int | None:
        if self.state != State.playing or self.playback is None:
            return None
        boundary = self.playback.next_boundary
        if boundary is None:
            return None
        if boundary == self.playback.deadline:
            boundary += 1
        rate = self.score.timebase.rate
        numerator = boundary * rate.denominator * NANOSECONDS
        target_ns = -(-numerator // rate.numerator)
        delay = max(1, -(-(target_ns - self._elapsed_ns()) // 1_000_000))
        return (
            min(delay, ANIMATION_INTERVAL_MS)
            if self.playback.transition is not None and not self.playback.held
            else delay
        )

    def _exact_tick(self) -> Fraction:
        rate = self.score.timebase.rate
        return Fraction(
            self._elapsed_ns() * rate.numerator, rate.denominator * NANOSECONDS
        )

    def _elapsed_ns(self) -> int:
        if self.state == State.playing:
            return self._elapsed + self._clock() - self._started
        return self._elapsed

    def _evaluate(self, through: int) -> None:
        self.playback = evaluate_slideshow(self.score.body, self._commands, through)
        self._through = through
        if self.playback.item is None:
            self._elapsed = self._elapsed_ns()
            self.state = State.finished
        elif self.score.body.accompaniment is not None:
            self._update_audio_clock(self.playback)

    def _update_audio_clock(self, playback: SlideshowPlayback) -> None:
        policy = self.score.body.manual_audio
        if policy == ManualAudioPolicy.seek:
            assert playback.local_tick is not None and playback.score_tick is not None
            entry = next(
                e for e in reversed(playback.run.events) if e.action == 'enter'
            )
            self._audio_shift = playback.score_tick - playback.local_tick - entry.tick
        elif policy == ManualAudioPolicy.pause:
            wait_from = None
            held_wait = None
            total = 0
            for event in playback.run.events:
                if event.action == 'enter':
                    if wait_from is not None:
                        total += max(0, event.tick - wait_from)
                    slide = self._slides[event.item]
                    mode = slide.advance or self.score.body.default_advance
                    wait_from = (
                        event.tick + slide.duration
                        if mode != Advance.automatic
                        else None
                    )
                    held_wait = None
                elif event.action == 'hold':
                    if (
                        event.detail == 'on'
                        and wait_from is not None
                        and event.tick < wait_from
                    ):
                        held_wait = wait_from - event.tick
                        wait_from = None
                    elif event.detail == 'off' and held_wait is not None:
                        wait_from = event.tick + held_wait
                        held_wait = None
            self._wait_ticks = total
            self._wait_from = wait_from
