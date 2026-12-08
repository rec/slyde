"""Clock and navigation for one prepared still show."""

from collections.abc import Callable
from enum import StrEnum, auto
from time import monotonic_ns

from ufor.slideshow import SlideshowScore
from ufor.slideshow_playback import (
    StillAction,
    StillCommand,
    StillPlayback,
    evaluate_still_run,
)

NANOSECONDS = 1_000_000_000
MAX_COMMANDS = 10_000


class State(StrEnum):
    ready = auto()
    playing = auto()
    paused = auto()
    finished = auto()
    failed = auto()
    closing = auto()


class Player:
    def __init__(
        self, score: SlideshowScore, clock: Callable[[], int] = monotonic_ns
    ) -> None:
        self.score = score
        self.state = State.ready
        self.playback: StillPlayback | None = None
        self._clock = clock
        self._started = 0
        self._elapsed = 0
        self._commands: list[StillCommand] = []

    @property
    def tick(self) -> int:
        rate = self.score.timebase.rate
        return self._elapsed_ns() * rate.numerator // (rate.denominator * NANOSECONDS)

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
            self._commands.clear()
            self.playback = None

    def toggle_pause(self) -> None:
        if self.state == State.playing:
            self._elapsed = self._elapsed_ns()
            self.state = State.paused
            self._evaluate(self.tick)
        elif self.state == State.paused:
            self._started = self._clock()
            self.state = State.playing

    def move(self, action: StillAction) -> None:
        if self.state in (State.playing, State.paused):
            if len(self._commands) >= MAX_COMMANDS:
                raise ValueError('This run reached the navigation command limit')
            tick = self.tick
            self._commands.append(StillCommand(action=action, tick=tick))
            self._evaluate(tick)

    def wake(self) -> None:
        if self.state == State.playing:
            # Keep the current tick open for operator commands at its deadline.
            through = self.tick - 1
            if (
                self.playback
                and self.playback.deadline is not None
                and through >= self.playback.deadline
            ):
                self._evaluate(through)

    def delay_ms(self) -> int | None:
        if (
            self.state != State.playing
            or self.playback is None
            or self.playback.deadline is None
        ):
            return None
        rate = self.score.timebase.rate
        numerator = (self.playback.deadline + 1) * rate.denominator * NANOSECONDS
        target_ns = -(-numerator // rate.numerator)
        return max(1, -(-(target_ns - self._elapsed_ns()) // 1_000_000))

    def _elapsed_ns(self) -> int:
        if self.state == State.playing:
            return self._elapsed + self._clock() - self._started
        return self._elapsed

    def _evaluate(self, through: int) -> None:
        self.playback = evaluate_still_run(self.score.body, self._commands, through)
        if self.playback.item is None:
            self._elapsed = self._elapsed_ns()
            self.state = State.finished
