"""Qt operator and presentation window for a still show."""

from collections.abc import Callable
from concurrent.futures import Future, ThreadPoolExecutor
from pathlib import Path
from threading import Event

from reccy.runtime.assets import AssetCacheError
from ufor.slideshow import Fit, SlideshowScore
from ufor.slideshow_playback import StillAction

from .media import image_target, load_slide, prepare_show
from .player import Player, State

# isort: split
from PySide6.QtCore import QRectF, Qt, QTimer
from PySide6.QtGui import (
    QAction,
    QCloseEvent,
    QImage,
    QKeySequence,
    QPainter,
    QPaintEvent,
)
from PySide6.QtWidgets import (
    QApplication,
    QFileDialog,
    QLabel,
    QMainWindow,
    QToolBar,
    QVBoxLayout,
    QWidget,
)

type WorkResult = tuple[SlideshowScore, dict[str, QImage]] | dict[str, QImage]


class Surface(QWidget):
    def __init__(self) -> None:
        super().__init__()
        self.image: QImage | None = None
        self.fit = Fit.contain
        self.blackout = False

    def paintEvent(self, event: QPaintEvent) -> None:
        with QPainter(self) as painter:
            painter.fillRect(self.rect(), Qt.GlobalColor.black)
            if self.image is not None and not self.blackout:
                painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
                painter.drawImage(
                    image_target(self.image, QRectF(self.rect()), self.fit), self.image
                )


class Window(QMainWindow):
    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle('slyde')
        self.resize(960, 660)
        self.player: Player | None = None
        self.path: Path | None = None
        self.images: dict[str, QImage] = {}
        self.surface = Surface()
        self.status = QLabel('Open a slideshow to begin.')
        self.description = QLabel()
        for label in (self.status, self.description):
            label.setWordWrap(True)
            label.setTextFormat(Qt.TextFormat.PlainText)
        center = QWidget()
        layout = QVBoxLayout(center)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.surface, 1)
        layout.addWidget(self.status)
        layout.addWidget(self.description)
        self.setCentralWidget(center)

        self.worker = ThreadPoolExecutor(
            max_workers=1, thread_name_prefix='slyde-image'
        )
        self.cancelled = Event()
        self.future: Future[WorkResult] | None = None
        self.pending: Callable[[], WorkResult] | None = None
        self.loading: str | None = None
        self.preparing = False
        self.initial_fullscreen = False
        self.startup_failed = False
        self.closing = False
        self.poller = QTimer(self)
        self.poller.setInterval(25)
        self.poller.timeout.connect(self._receive)
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self._wake)

        tools = QToolBar('Slideshow')
        tools.setMovable(False)
        self.addToolBar(tools)
        menu = self.menuBar().addMenu('Slideshow')
        options: list[tuple[str, list[str], Callable[[], object]]] = [
            ('Open…', [], self.open_score),
            ('Play', [], self._play),
            ('Back', ['Left', 'PgUp'], lambda: self._move(StillAction.back)),
            ('Next', ['Right', 'PgDown'], lambda: self._move(StillAction.next)),
            ('Hold', ['H'], lambda: self._move(StillAction.hold)),
            ('Pause / Resume', ['Space'], self._pause),
            ('Blackout', ['B'], self._blackout),
            ('Fullscreen', ['F'], self._fullscreen),
            ('Leave fullscreen', ['Esc'], self.showNormal),
            ('Stop', [], self._stop),
            ('Quit', [], self.close),
        ]
        for name, keys, callback in options:
            action = QAction(name, self)
            action.setShortcuts([QKeySequence(k) for k in keys])
            if name == 'Open…':
                action.setShortcuts(QKeySequence.StandardKey.Open)
            elif name == 'Quit':
                action.setShortcuts(QKeySequence.StandardKey.Quit)
            action.setAutoRepeat(False)
            action.triggered.connect(callback)
            menu.addAction(action)
            if name not in ('Leave fullscreen', 'Quit'):
                tools.addAction(action)

    def open_score(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self, 'Open slideshow', '', 'Slideshow (*.toml *.json)'
        )
        if path:
            self.load(Path(path))

    def load(self, path: Path) -> None:
        self.timer.stop()
        self._cancel()
        self.player = None
        self.path = path.absolute()
        self.images.clear()
        self.surface.image = None
        self.surface.setAccessibleName('')
        self.surface.update()
        self.description.clear()
        self.status.setText(f'Preparing {path.name}…')
        self.preparing = True
        token = self.cancelled
        self._submit(lambda: prepare_show(path.absolute(), token))

    def closeEvent(self, event: QCloseEvent) -> None:
        self.closing = True
        if self.player is not None:
            self.player.state = State.closing
        self.timer.stop()
        self.poller.stop()
        self._cancel()
        self.worker.shutdown(wait=False, cancel_futures=True)
        event.accept()

    def _cancel(self) -> None:
        self.cancelled.set()
        self.cancelled = Event()
        self.pending = None
        self.loading = None
        if self.future is not None:
            self.future.cancel()

    def _submit(self, work: Callable[[], WorkResult]) -> None:
        self.pending = work
        if self.future is None:
            self.future = self.worker.submit(work)
            self.pending = None
        self.poller.start()

    def _receive(self) -> None:
        future = self.future
        if self.closing or future is None or not future.done():
            return
        self.future = None
        if self.pending is not None:
            self._submit(self.pending)
            return
        self.poller.stop()
        if future.cancelled():
            return
        try:
            result = future.result()
        except (ValueError, OSError, AssetCacheError) as error:
            if self.preparing or self.loading is not None:
                self._failure(error)
            return
        if isinstance(result, tuple):
            if self.preparing:
                score, self.images = result
                self.player = Player(score)
                self.startup_failed = False
                self.preparing = False
                self.status.setText(f'{score.title} · Ready')
                self._refresh()
                if self.initial_fullscreen:
                    self.showFullScreen()
                    self.initial_fullscreen = False
        elif self.loading is not None:
            self.loading = None
            self.images.update(result)
            self._refresh()

    def _play(self) -> None:
        self._operate(Player.play)

    def _move(self, action: StillAction) -> None:
        self._operate(lambda player: player.move(action))

    def _pause(self) -> None:
        self._operate(Player.toggle_pause)

    def _wake(self) -> None:
        self._operate(Player.wake)

    def _operate(self, command: Callable[[Player], None]) -> None:
        if self.player is None:
            return
        try:
            command(self.player)
            self._refresh()
        except ValueError as error:
            self._failure(error)

    def _stop(self) -> None:
        self._cancel()
        self.timer.stop()
        self.preparing = False
        if self.player is not None:
            self.player.stop()
            self._refresh()
        else:
            self.status.setText('Open a slideshow to begin.')

    def _blackout(self) -> None:
        self.surface.blackout = not self.surface.blackout
        self.surface.update()
        self._refresh()

    def _fullscreen(self) -> None:
        if self.isFullScreen():
            self.showNormal()
        else:
            self.showFullScreen()

    def _failure(self, error: Exception) -> None:
        if self.preparing:
            self.startup_failed = True
        self.preparing = False
        self.loading = None
        self.timer.stop()
        if self.player is not None:
            self.player.state = State.failed
        self.status.setText(f'Failed · {error}')

    def _refresh(self) -> None:
        player = self.player
        if player is None or self.path is None or player.state == State.failed:
            return
        playback = player.playback
        current = (
            playback.item if playback is not None else player.score.body.items[0].name
        )
        self.timer.stop()
        if current is None:
            self.status.setText(f'{player.score.title} · Finished')
            self.description.clear()
            return
        items = player.score.body.items
        index = next(i for i, s in enumerate(items) if s.name == current)
        slide = items[index]
        following = items[index + 1].name if index + 1 < len(items) else None
        self.images = {
            n: image for n, image in self.images.items() if n in (current, following)
        }
        image = self.images.get(current)
        if image is not None and player.state != State.ready:
            self.surface.image, self.surface.fit = image, slide.fit
            self.surface.setAccessibleName(slide.alt)
            self.surface.update()
        else:
            self.surface.image = None
            self.surface.setAccessibleName('')
            self.surface.update()
        missing = next(
            (s for s in items[index : index + 2] if s.name not in self.images), None
        )
        if missing is not None and self.loading != missing.name:
            self._cancel()
            self.loading = missing.name
            asset = next(a for a in player.score.body.assets if a.name == missing.asset)
            root = self.path.parent
            self._submit(lambda: {missing.name: load_slide(root, asset, missing)})
        mode = (slide.advance or player.score.body.default_advance).value
        held = ' · Hold' if playback is not None and playback.held else ''
        black = ' · Blackout' if self.surface.blackout else ''
        self.status.setText(
            f'{player.state.value.capitalize()} · {slide.name} · {mode} · '
            f'tick {player.tick}{held}{black}'
        )
        self.description.setText(
            ' · '.join(v for v in (slide.alt, slide.description) if v)
        )
        if (delay := player.delay_ms()) is not None:
            self.timer.start(min(delay, 2_147_483_647))


def run_window(path: Path | None, fullscreen: bool, display: int | None) -> int:
    app = QApplication(['slyde'])
    window = Window()
    if display is not None:
        screens = app.screens()
        if not 0 <= display < len(screens):
            raise ValueError(
                f'Unknown display index {display}; {len(screens)} available'
            )
        window.move(screens[display].availableGeometry().topLeft())
    window.initial_fullscreen = fullscreen
    window.show()
    if path is not None:
        window.load(path)
    else:
        QTimer.singleShot(0, window.open_score)
    result = app.exec()
    return result or int(window.startup_failed)
