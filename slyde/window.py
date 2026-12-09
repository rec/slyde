"""Qt operator and presentation windows."""

from collections.abc import Callable
from contextlib import closing
from fractions import Fraction
from math import ceil
from pathlib import Path
from signal import SIGINT, signal

from ufor.slideshow import Fit, Slide, VisualKind
from ufor.slideshow_playback import PlaybackAction

from .media import PreparedShow, image_target, transform_visual
from .player import ANIMATION_INTERVAL_MS, Player, State
from .preparation import Preparation
from .run_report import RunReport

# isort: split
from PySide6.QtCore import QEvent, QRectF, QSettings, Qt, QTimer, Signal
from PySide6.QtGui import (
    QAction,
    QCloseEvent,
    QColor,
    QDragEnterEvent,
    QDropEvent,
    QFileOpenEvent,
    QImage,
    QKeySequence,
    QPainter,
    QPaintEvent,
    QScreen,
)
from PySide6.QtMultimedia import QAudioDevice, QMediaDevices
from PySide6.QtWidgets import (
    QApplication,
    QComboBox,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QMenu,
    QMessageBox,
    QToolBar,
    QVBoxLayout,
    QWidget,
)

from .audio import AudioOutput
from .video import VideoDecoder


class Application(QApplication):
    file_opened = Signal(str)

    def event(self, event: QEvent) -> bool:
        if isinstance(event, QFileOpenEvent) and (path := event.url().toLocalFile()):
            self.file_opened.emit(path)
            return True
        return super().event(event)


class Surface(QWidget):
    painted = Signal()

    def __init__(self) -> None:
        super().__init__()
        self.image: QImage | None = None
        self.fit = Fit.contain
        self.blackout = False
        self.transition: tuple[QImage, Fit, str, float] | None = None
        self.caption = ''
        self.presented_items: tuple[str, ...] = ()

    def paintEvent(self, event: QPaintEvent) -> None:
        with QPainter(self) as painter:
            painter.fillRect(self.rect(), Qt.GlobalColor.black)
            if not self.blackout:
                viewport = QRectF(self.rect())
                painter.save()
                self._paint_visual(painter, viewport)
                painter.restore()
                if self.caption:
                    self._paint_caption(painter, viewport)
        self.painted.emit()

    def _paint_visual(self, painter: QPainter, viewport: QRectF) -> None:
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        if self.transition is None:
            if self.image is not None:
                painter.drawImage(
                    image_target(self.image, viewport, self.fit), self.image
                )
            return
        outgoing, fit, effect, progress = self.transition
        painter.drawImage(image_target(outgoing, viewport, fit), outgoing)
        if self.image is None or progress <= 0:
            return
        if effect == 'wipe':
            viewport_clip = QRectF(0, 0, viewport.width() * progress, viewport.height())
            painter.setClipRect(viewport_clip)
            painter.fillRect(viewport, Qt.GlobalColor.black)
            painter.drawImage(image_target(self.image, viewport, self.fit), self.image)
        else:
            ratio = self.devicePixelRatioF()
            layer = QImage(self.size() * ratio, QImage.Format.Format_RGB32)
            layer.setDevicePixelRatio(ratio)
            layer.fill(Qt.GlobalColor.black)
            with QPainter(layer) as fill:
                fill.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
                fill.drawImage(image_target(self.image, viewport, self.fit), self.image)
            painter.setOpacity(progress)
            painter.drawImage(0, 0, layer)

    def _paint_caption(self, painter: QPainter, viewport: QRectF) -> None:
        font = painter.font()
        font.setPixelSize(max(14, min(64, round(viewport.height() * 0.055))))
        painter.setFont(font)
        flags = Qt.AlignmentFlag.AlignHCenter.value | Qt.TextFlag.TextWordWrap.value
        panel = viewport.adjusted(
            viewport.width() * 0.08, 0, -viewport.width() * 0.08, 0
        )
        extent = painter.boundingRect(panel, flags, self.caption)
        margin = font.pixelSize() / 4
        height = min(extent.height(), viewport.height() * 0.8)
        panel.setTop(viewport.bottom() - height - viewport.height() * 0.07)
        panel.setHeight(height)
        painter.fillRect(
            panel.adjusted(-margin, -margin, margin, margin), QColor(0, 0, 0, 200)
        )
        painter.setPen(Qt.GlobalColor.white)
        painter.drawText(panel, flags, self.caption)


class Window(QMainWindow):
    def __init__(self, worker_executable: Path | None = None) -> None:
        super().__init__()
        self.setWindowTitle('slyde')
        self.resize(960, 660)
        self.setAcceptDrops(True)
        self.settings = QSettings('slyde', 'slyde')
        self.player: Player | None = None
        self.path: Path | None = None
        self.prepared: PreparedShow | None = None
        self.images: dict[str, QImage] = {}
        self.decoders: dict[str, VideoDecoder] = {}
        self.audio: AudioOutput | None = None
        self.report: RunReport | None = None
        self.previous_report: RunReport | None = None
        self.run_output: Path | None = None
        self.last_presentation: tuple[object, ...] | None = None
        self.surface = Surface()
        self.surface.setAccessibleName('Current slide preview')
        self.surface.painted.connect(lambda: self._observe_presentation(self.surface))
        self.next_surface = Surface()
        self.next_surface.setAccessibleName('Next slide preview')
        self.audience = Surface()
        self.audience.setWindowTitle('slyde presentation')
        self.audience.painted.connect(lambda: self._observe_presentation(self.audience))
        self.output_screen: QScreen | None = None
        self.status = QLabel('Open a slideshow to begin.')
        self.description = QLabel()
        self.run_status = QLabel()
        self.run_status.hide()
        for label in (self.status, self.description, self.run_status):
            label.setWordWrap(True)
            label.setTextFormat(Qt.TextFormat.PlainText)
        center = QWidget()
        layout = QVBoxLayout(center)
        layout.setContentsMargins(0, 0, 0, 0)
        previews = QHBoxLayout()
        previews.addWidget(self.surface, 3)
        previews.addWidget(self.next_surface, 1)
        layout.addLayout(previews, 1)
        layout.addWidget(self.status)
        layout.addWidget(self.description)
        layout.addWidget(self.run_status)
        self.setCentralWidget(center)

        self.worker_executable = worker_executable
        self.preparation: Preparation | None = None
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
        self.timer.setTimerType(Qt.TimerType.PreciseTimer)
        self.timer.timeout.connect(self._wake)

        tools = QToolBar('Slideshow')
        tools.setMovable(False)
        self.addToolBar(tools)
        self.displays = QComboBox()
        self.displays.setAccessibleName('Audience display')
        self.displays.setToolTip('Audience display')
        self._refresh_displays()
        self.displays.activated.connect(self._select_display)
        tools.addWidget(self.displays)
        self.caption_tracks = QComboBox()
        self.caption_tracks.setAccessibleName('Caption language')
        self.caption_tracks.setToolTip('Caption language')
        self.caption_tracks.activated.connect(self._select_caption)
        self.caption_tracks.setEnabled(False)
        tools.addWidget(self.caption_tracks)
        self.audio_devices = QComboBox()
        self.audio_devices.setAccessibleName('Audio output')
        self.audio_devices.setToolTip('Audio output')
        self.audio_devices.activated.connect(self._select_audio)
        self.audio_devices.setEnabled(False)
        tools.addWidget(self.audio_devices)
        self.media_devices = QMediaDevices(self)
        self.media_devices.audioOutputsChanged.connect(self._audio_devices_changed)
        app = QApplication.instance()
        if isinstance(app, QApplication):
            app.screenAdded.connect(lambda screen: self._refresh_displays())
            app.screenRemoved.connect(self._display_removed)
        menu = self.menuBar().addMenu('Slideshow')
        self.recent_menu = QMenu('Open Recent', self)
        self.recent_menu.aboutToShow.connect(self._refresh_recent)
        self.recent_menu.triggered.connect(self._open_recent)
        self.cue_menu = QMenu('Cues', self)
        self.cue_menu.setEnabled(False)
        self.cue_menu.triggered.connect(self._cue)
        options: list[tuple[str, list[str], Callable[[], object]]] = [
            ('Open…', [], self.open_score),
            ('Play', [], self._play),
            ('Back', ['Left', 'PgUp'], lambda: self._move(PlaybackAction.back)),
            ('Next', ['Right', 'PgDown'], lambda: self._move(PlaybackAction.next)),
            ('Hold', ['H'], lambda: self._move(PlaybackAction.hold)),
            ('Pause / Resume', ['Space'], self._pause),
            ('Blackout', ['B'], self._blackout),
            ('Fullscreen', ['F'], self._fullscreen),
            ('Leave fullscreen', ['Esc'], self.audience.hide),
            ('Stop', [], self._stop),
            ('Save Run…', [], lambda: self._choose_run_output(self.report)),
            (
                'Save Previous Run…',
                [],
                lambda: self._choose_run_output(self.previous_report),
            ),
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
            if name in (
                'Back',
                'Next',
                'Hold',
                'Pause / Resume',
                'Blackout',
                'Fullscreen',
                'Leave fullscreen',
                'Quit',
            ):
                self.audience.addAction(action)
            if name == 'Open…':
                menu.addMenu(self.recent_menu)
            elif name == 'Next':
                menu.addMenu(self.cue_menu)
            if name not in ('Leave fullscreen', 'Quit', 'Save Previous Run…'):
                tools.addAction(action)
        about = QAction('About slyde', self)
        about.setMenuRole(QAction.MenuRole.AboutRole)
        about.triggered.connect(self._about)
        self.menuBar().addMenu('Help').addAction(about)

    def open_score(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self, 'Open slideshow', '', 'Slideshow (*.toml *.json)'
        )
        if path:
            self.load(Path(path))

    def _about(self) -> None:
        QMessageBox.about(
            self,
            'About slyde',
            '<p>slyde is an MIT-licensed slideshow player.</p>'
            '<p>It uses Qt and PySide6 under LGPLv3 and FFmpeg under LGPLv2.1 '
            'or later. See the accompanying THIRD_PARTY.md for license, '
            'source and library replacement information.</p>',
        )

    def dragEnterEvent(self, event: QDragEnterEvent) -> None:
        urls = event.mimeData().urls()
        if len(urls) == 1 and urls[0].isLocalFile():
            path = Path(urls[0].toLocalFile())
            if path.suffix.lower() in ('.json', '.toml'):
                event.acceptProposedAction()

    def dropEvent(self, event: QDropEvent) -> None:
        urls = event.mimeData().urls()
        if len(urls) == 1 and urls[0].isLocalFile():
            path = Path(urls[0].toLocalFile())
            if path.suffix.lower() in ('.json', '.toml'):
                self.load(path)
                event.acceptProposedAction()

    def load(self, path: Path) -> None:
        self.timer.stop()
        self._stop_audio()
        self._finish_report('replaced')
        if not self._cancel():
            return
        self._release_show()
        self.player = None
        self.path = path.absolute()
        self.images.clear()
        self.surface.image = None
        self.surface.transition = None
        self.surface.setAccessibleName('')
        self.surface.update()
        self.next_surface.image = None
        self.next_surface.update()
        self.audience.image = None
        self.audience.transition = None
        self.audience.update()
        self._set_caption('')
        self.caption_tracks.clear()
        self.caption_tracks.setEnabled(False)
        self.audio_devices.clear()
        self.audio_devices.setEnabled(False)
        self.description.clear()
        self.cue_menu.clear()
        self.cue_menu.setEnabled(False)
        self.status.setText(f'Preparing {path.name}…')
        self.preparing = True
        try:
            self.preparation = Preparation(path.absolute(), self.worker_executable)
        except OSError as error:
            self._failure(error)
        else:
            self.poller.start()

    def closeEvent(self, event: QCloseEvent) -> None:
        self._stop_audio()
        if not self._finish_report('closed'):
            if self.player is not None and self.player.state in (
                State.playing,
                State.buffering,
            ):
                self._pause()
            event.ignore()
            return
        self.closing = True
        self.audience.close()
        if self.player is not None:
            self.player.state = State.closing
        self.timer.stop()
        self.poller.stop()
        self._cancel()
        self._release_show()
        event.accept()

    def _cancel(self) -> bool:
        self.poller.stop()
        self.loading = None
        if self.preparation is not None:
            try:
                self.preparation.close()
            except OSError as error:
                self._failure(error)
                return False
            self.preparation = None
        return True

    def _recent_paths(self) -> list[str]:
        value = self.settings.value('recent', [])
        if isinstance(value, list):
            return [p for p in value if isinstance(p, str)]
        if isinstance(value, str):
            return [value]
        return []

    def _refresh_recent(self) -> None:
        self.recent_menu.clear()
        paths = self._recent_paths()
        if not paths:
            self.recent_menu.addAction('No recent shows').setEnabled(False)
        for path in paths:
            action = self.recent_menu.addAction(path.replace('&', '&&'))
            action.setData(path)

    def _open_recent(self, action: QAction) -> None:
        if isinstance(path := action.data(), str):
            self.load(Path(path))

    def _receive(self) -> None:
        job = self.preparation
        if self.closing or job is None or not job.ready():
            return
        self.preparation = None
        self.poller.stop()
        try:
            with closing(job):
                result = job.take_show() if self.preparing else job.take_image()
        except (ValueError, OSError) as error:
            self._failure(error)
            return
        if isinstance(result, PreparedShow):
            if self.preparing:
                self.prepared = result
                score = result.score
                self.images = result.images.copy()
                self.player = Player(score)
                self._list_audio_devices(default=True)
                self.caption_tracks.addItem('Captions off')
                for index, track in enumerate(result.captions):
                    self.caption_tracks.addItem(track.language, index)
                self.caption_tracks.setEnabled(bool(result.captions))
                if result.captions:
                    self.caption_tracks.setCurrentIndex(1)
                cues = dict.fromkeys(
                    s.cue for s in score.body.items if s.cue is not None
                )
                for cue in cues:
                    self.cue_menu.addAction(cue.replace('&', '&&')).setData(cue)
                self.cue_menu.setEnabled(bool(cues))
                if self.path is not None:
                    path = str(self.path)
                    recent = [p for p in self._recent_paths() if p != path]
                    self.settings.setValue('recent', [path, *recent[:7]])
                self.startup_failed = False
                self.preparing = False
                self.status.setText(f'{score.title} · Ready')
                self._refresh()
                if self.initial_fullscreen:
                    self._fullscreen()
                    self.initial_fullscreen = False
            else:
                result.close()
        elif self.loading is not None:
            self.images[self.loading] = result
            self.loading = None
            self._refresh()

    def _play(self) -> None:
        if (
            self.prepared is not None
            and self.prepared.audio is not None
            and not isinstance(self.audio_devices.currentData(), QAudioDevice)
        ):
            self.status.setText('Select an audio output before playing this show.')
            return
        if (
            self.player is not None
            and self.path is not None
            and self.player.state in (State.ready, State.finished)
        ):
            self.previous_report = self.report
            self.report = RunReport(self.player.score, self.path)
            self.last_presentation = None
            self.run_status.hide()
            self.report.record('play', 0)
        self._operate(Player.play)

    def _move(self, action: PlaybackAction, cue: str | None = None) -> None:
        def move(player: Player) -> None:
            if player.move(action, cue):
                self._record(action.value, **({'cue': cue} if cue is not None else {}))

        self._operate(move)

    def _cue(self, action: QAction) -> None:
        if isinstance(cue := action.data(), str):
            self._move(PlaybackAction.cue, cue)

    def _pause(self) -> None:
        if self.player is not None:
            if self.player.state in (State.playing, State.buffering):
                self._record('pause')
            elif self.player.state == State.paused:
                self._record('resume')
        self._operate(Player.toggle_pause)

    def _wake(self) -> None:
        self._operate(Player.wake)

    def _operate(self, command: Callable[[Player], None]) -> None:
        if self.player is None:
            return
        try:
            command(self.player)
            self._refresh()
        except (OSError, ValueError) as error:
            self._failure(error)

    def _stop(self) -> None:
        self._record('stop')
        self._stop_audio()
        self._finish_report('stopped')
        self._cancel()
        self._stop_decoders()
        self.timer.stop()
        self.preparing = False
        if self.player is not None:
            self.player.stop()
            if self.prepared is not None:
                self.images = self.prepared.images.copy()
            self._refresh()
        else:
            self.status.setText('Open a slideshow to begin.')

    def _blackout(self) -> None:
        self.surface.blackout = not self.surface.blackout
        self.audience.blackout = self.surface.blackout
        self._record('blackout', enabled=self.surface.blackout)
        self.surface.update()
        self.audience.update()
        self._refresh()

    def _fullscreen(self) -> None:
        if self.audience.isVisible():
            self.audience.hide()
            return
        screen = self.displays.currentData()
        if not isinstance(screen, QScreen):
            self.status.setText('Select an audience display.')
            return
        self.output_screen = screen
        self.audience.winId()
        if (handle := self.audience.windowHandle()) is not None:
            handle.setScreen(screen)
        self.audience.setGeometry(screen.geometry())
        self.audience.showFullScreen()

    def _refresh_displays(self, *, removed: QScreen | None = None) -> None:
        selected = self.displays.currentData()
        self.displays.clear()
        self.displays.addItem('Select display')
        for screen in QApplication.screens():
            if screen != removed:
                self.displays.addItem(screen.name() or 'Display', screen)
        self.displays.setCurrentIndex(max(0, self.displays.findData(selected)))

    def _select_display(self, index: int) -> None:
        if self.audience.isVisible():
            self.audience.hide()
            self._fullscreen()

    def _select_caption(self, index: int) -> None:
        self._record('caption-track', label=self.caption_tracks.currentText())
        self._refresh()

    def _list_audio_devices(self, *, default: bool = False) -> bool:
        chosen = self.audio_devices.currentData()
        self.audio_devices.clear()
        audio = self.prepared is not None and self.prepared.audio is not None
        self.audio_devices.setEnabled(audio)
        if not audio:
            return False
        self.audio_devices.addItem('Select audio output')
        if default:
            chosen = QMediaDevices.defaultAudioOutput()
        for index, device in enumerate(QMediaDevices.audioOutputs(), 1):
            self.audio_devices.addItem(device.description(), device)
            if isinstance(chosen, QAudioDevice) and device.id() == chosen.id():
                self.audio_devices.setCurrentIndex(index)
        return (
            isinstance(chosen, QAudioDevice) and self.audio_devices.currentIndex() == 0
        )

    def _audio_devices_changed(self) -> None:
        if self._list_audio_devices():
            self._pause_for_device_change(
                'Audio output disconnected. Select an output.'
            )

    def _select_audio(self, index: int) -> None:
        self._pause_for_device_change('Audio output changed. Resume to continue.')

    def _pause_for_device_change(self, message: str) -> None:
        player = self.player
        if player is not None and player.state in (State.playing, State.buffering):
            self._record('audio-output-change', detail=message)
            self._operate(Player.toggle_pause)
            self._stop_audio()
            self.status.setText(message)
        else:
            self._stop_audio()

    def _stop_audio(self) -> None:
        if self.audio is not None:
            self.audio.close()
            self.audio = None

    def _sync_audio(self, player: Player) -> tuple[int | None, str]:
        if self.prepared is None or self.prepared.audio is None:
            return None, ''
        source = self.prepared.audio
        position = player.audio_position
        if position is None:
            return None, 'Audio ready'
        if position.time_us < 0:
            if self.audio is not None:
                self.audio.synchronize(position)
            delay = max(1, ceil(-position.time_us / 1000)) if position.running else None
            return delay, 'Audio waiting'
        if self.audio is None and position.running:
            if position.time_us >= source.length_us:
                return None, 'Audio ended'
            device = self.audio_devices.currentData()
            if not isinstance(device, QAudioDevice):
                raise ValueError('Selected audio output is unavailable')
            self.audio = AudioOutput(source, device)
        if self.audio is not None:
            self.audio.synchronize(position)
            if self.audio.ended or (
                position.time_us >= source.length_us and self.audio.position_us is None
            ):
                self._stop_audio()
                return None, 'Audio ended'
        return (
            (ANIMATION_INTERVAL_MS, 'Audio playing')
            if position.running
            else (None, 'Audio paused')
        )

    def _set_caption(self, caption: str) -> None:
        self.surface.caption = self.audience.caption = caption
        self.surface.update()
        self.audience.update()

    def _sync_caption(self, player: Player) -> int | None:
        index = self.caption_tracks.currentData()
        with_audio = self.prepared is not None and self.prepared.audio is not None
        if with_audio:
            position = self.audio.position_us if self.audio is not None else None
        else:
            position = player.score_time_us
        if self.prepared is None or not isinstance(index, int) or position is None:
            self._set_caption('')
            return None
        text, next_boundary = self.prepared.captions[index].at(position)
        self._set_caption(text)
        if with_audio:
            # The audio feed already wakes the player while samples are moving.
            return None
        playback = player.playback
        if (
            next_boundary is not None
            and player.state == State.playing
            and playback is not None
            and not playback.held
            and not playback.waiting
        ):
            return max(1, ceil((next_boundary - position) / 1000))
        return None

    def _display_removed(self, screen: QScreen) -> None:
        if screen == self.output_screen:
            presented = self.audience.isVisible()
            self.audience.hide()
            self.output_screen = None
            if (
                presented
                and self.player is not None
                and self.player.state in (State.playing, State.buffering)
            ):
                self._pause()
            if presented:
                self._record('display-loss')
                self.status.setText('Audience display disconnected. Select a display.')
        self._refresh_displays(removed=screen)

    def _failure(self, error: Exception) -> None:
        self._record('failure', detail=str(error))
        self._stop_audio()
        self._finish_report('failed')
        if self.preparing:
            self.startup_failed = True
        self.preparing = False
        self.loading = None
        self.timer.stop()
        self._stop_decoders()
        if self.player is not None:
            self.player.state = State.failed
        self.status.setText(f'Failed · {error}')

    def _record(self, action: str, **facts: object) -> None:
        if self.report is not None and self.player is not None:
            self.report.record(action, self.player.tick, **facts)

    def _observe_presentation(self, surface: Surface) -> None:
        if (
            self.report is None
            or self.report.termination is not None
            or not surface.isVisible()
            or (surface is self.audience) != self.audience.isVisible()
        ):
            return
        items = surface.presented_items if not surface.blackout else ()
        caption = surface.caption if not surface.blackout else ''
        video = {
            n: decoder.frame_start_us
            for n in items
            if (decoder := self.decoders.get(n)) is not None
            and decoder.frame_start_us is not None
        }
        signature = (
            items,
            caption,
            surface.blackout,
            surface is self.audience,
            tuple(video),
        )
        if signature == self.last_presentation:
            return
        self.last_presentation = signature
        position = self.audio.position_us if self.audio is not None else None
        self._record(
            'painted',
            surface='audience' if surface is self.audience else 'operator',
            items=list(items),
            caption=caption or None,
            blackout=surface.blackout,
            video_pts_us=video,
            audio_range_us=int(position) if position is not None else None,
        )

    def _finish_report(self, reason: str) -> bool:
        if (
            self.report is None
            or self.report.termination is not None
            or self.player is None
        ):
            return True
        playback = self.player.playback
        self.report.finish(
            reason, self.player.tick, playback.run if playback is not None else None
        )
        if self.run_output is None:
            return True
        path = self.run_output
        self.run_output = None
        return self._save_report(self.report, path)

    def _choose_run_output(self, report: RunReport | None) -> None:
        if report is None:
            self.run_status.setText('No run has been recorded.')
            self.run_status.show()
            return
        path, _ = QFileDialog.getSaveFileName(
            self,
            'Save run report',
            f'{report.score.name}.slyde-run.json',
            'JSON (*.json)',
        )
        if path:
            self._save_report(report, Path(path))

    def _save_report(self, report: RunReport, path: Path) -> bool:
        playback = (
            self.player.playback
            if self.player is not None and report is self.report
            else None
        )
        self.run_status.show()
        try:
            report.save(path, playback.run if playback is not None else None)
        except (OSError, ValueError) as error:
            self.run_status.setText(
                f'Run report retained in memory. Could not save {path.name}: {error}'
            )
            return False
        self.run_status.setText(f'Run report saved to {path.name}.')
        return True

    def _stop_decoders(self) -> None:
        for decoder in self.decoders.values():
            decoder.close()
        self.decoders.clear()

    def _release_show(self) -> None:
        self._stop_decoders()
        self._stop_audio()
        if self.prepared is not None:
            self.prepared.close()
            self.prepared = None

    def _sync_video(
        self,
        player: Player,
        slide: Slide,
        outgoing: Slide | None,
        upcoming: Slide | None,
    ) -> bool:
        prepared = self.prepared
        if prepared is None or player.state == State.ready:
            return False
        active = [
            s for s in (slide, outgoing) if s is not None and s.name in prepared.videos
        ]
        required = active.copy()
        if (
            upcoming is not None
            and upcoming.name in prepared.videos
            and len(required) < 2
        ):
            required.append(upcoming)
        names = {s.name for s in required}
        for name in tuple(self.decoders):
            if name not in names:
                self.decoders.pop(name).close()
        held = player.playback is not None and player.playback.held
        for item in required:
            name = item.name
            position = player.visual_time_us(name)
            running = (
                position is not None and player.state == State.playing and not held
            )
            if (decoder := self.decoders.get(name)) is None:
                decoder = VideoDecoder(prepared.videos[name], self)
                self.decoders[name] = decoder
                decoder.frame_ready.connect(
                    lambda s=item, d=decoder: self._video_frame(s, d),
                    Qt.ConnectionType.QueuedConnection,
                )
                decoder.failed.connect(
                    lambda error, s=item, d=decoder: self._video_error(s, d, error),
                    Qt.ConnectionType.QueuedConnection,
                )
                decoder.synchronize(position or Fraction(0), running)
                decoder.open()
            else:
                decoder.synchronize(position or Fraction(0), running)
        return bool(active) and player.state == State.playing and not held

    def _video_frame(self, slide: Slide, decoder: VideoDecoder) -> None:
        if self.decoders.get(slide.name) is decoder and decoder.image is not None:
            self.images[slide.name] = transform_visual(decoder.image, slide)
            self._wake()

    def _video_error(self, slide: Slide, decoder: VideoDecoder, error: str) -> None:
        if self.decoders.get(slide.name) is decoder:
            self._failure(ValueError(f'{slide.name} (asset {slide.asset}): {error}'))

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
            self._stop_decoders()
            self._finish_report('finished')
            self._stop_audio()
            self._set_caption('')
            self.status.setText(f'{player.score.title} · Finished')
            self.description.clear()
            self.next_surface.image = None
            self.next_surface.update()
            return
        items = player.score.body.items
        index = next(i for i, s in enumerate(items) if s.name == current)
        slide = items[index]
        upcoming = items[index + 1] if index + 1 < len(items) else None
        transition = playback.transition if playback is not None else None
        outgoing = items[index - 1] if transition is not None else None
        waiting = player.state != State.ready and any(
            item is not None
            and item.visual_kind == VisualKind.image
            and item.name not in self.images
            for item in (slide, outgoing)
        )
        if player.wait_for_visual(waiting):
            self._record('buffer', enabled=waiting)
        video_running = self._sync_video(player, slide, outgoing, upcoming)
        needed = [slide]
        if outgoing is not None:
            needed.append(outgoing)
        if upcoming is not None:
            needed.append(upcoming)
        names = {s.name for s in needed}
        self.images = {n: image for n, image in self.images.items() if n in names}
        self.next_surface.image = self.images.get(upcoming.name) if upcoming else None
        if upcoming is not None:
            self.next_surface.fit = upcoming.fit
        self.next_surface.setAccessibleName(upcoming.alt if upcoming else '')
        self.next_surface.update()
        if not waiting:
            self._present_visual(player, slide, outgoing)
        missing = next(
            (
                s
                for s in needed
                if s.visual_kind == VisualKind.image and s.name not in self.images
            ),
            None,
        )
        if missing is not None and self.loading != missing.name:
            if not self._cancel():
                return
            assert self.prepared is not None and self.prepared.directory is not None
            try:
                self.preparation = Preparation(
                    self.path,
                    self.worker_executable,
                    score=self.prepared.directory / 'score.json',
                    item=missing.name,
                )
            except OSError as error:
                self._failure(error)
                return
            self.loading = missing.name
            self.poller.start()
        mode = (slide.advance or player.score.body.default_advance).value
        if slide.cue is not None:
            mode = f'{mode} {slide.cue}'
        held = ' · Hold' if playback is not None and playback.held else ''
        black = ' · Blackout' if self.surface.blackout else ''
        audio_delay, audio = self._sync_audio(player)
        audio_status = f' · {audio}' if audio else ''
        self.status.setText(
            f'{player.state.value.capitalize()} · {slide.name} · {mode} · '
            f'tick {player.tick}{held}{black}{audio_status}'
        )
        self.description.setText(
            ' · '.join(v for v in (slide.alt, slide.description) if v)
        )
        delay = player.delay_ms()
        caption_delay = self._sync_caption(player) if not waiting else None
        if caption_delay is not None:
            delay = min(delay, caption_delay) if delay is not None else caption_delay
        if audio_delay is not None:
            delay = min(delay, audio_delay) if delay is not None else audio_delay
        if video_running:
            delay = (
                min(delay, ANIMATION_INTERVAL_MS)
                if delay is not None
                else ANIMATION_INTERVAL_MS
            )
        if delay is not None:
            self.timer.start(min(delay, 2_147_483_647))

    def _present_visual(
        self, player: Player, slide: Slide, outgoing: Slide | None
    ) -> None:
        image = self.images.get(slide.name) if player.state != State.ready else None
        self.surface.image, self.surface.fit = image, slide.fit
        self.surface.setAccessibleName(slide.alt if image is not None else '')
        self.surface.transition = None
        transition = player.playback.transition if player.playback is not None else None
        progress = player.transition_progress
        presented = []
        if (
            transition is not None
            and outgoing is not None
            and (prior := self.images.get(outgoing.name)) is not None
            and progress is not None
        ):
            self.surface.transition = (prior, outgoing.fit, transition.kind, progress)
            if progress < 1:
                presented.append(outgoing.name)
        if image is not None and (self.surface.transition is None or progress):
            presented.append(slide.name)
        self.audience.image = self.surface.image
        self.audience.fit = self.surface.fit
        self.audience.transition = self.surface.transition
        self.surface.presented_items = self.audience.presented_items = tuple(presented)
        self.surface.update()
        self.audience.update()


def run_window(
    path: Path | None,
    fullscreen: bool,
    display: int | None,
    run_output: Path | None = None,
    *,
    worker_executable: Path | None = None,
) -> int:
    app = Application(['slyde'])
    window = Window(worker_executable)
    window.run_output = run_output.absolute() if run_output is not None else None
    app.file_opened.connect(lambda path: window.load(Path(path)))
    if display is not None:
        screens = app.screens()
        if not 0 <= display < len(screens):
            raise ValueError(
                f'Unknown display index {display}; {len(screens)} available'
            )
        window.displays.setCurrentIndex(display + 1)
    if fullscreen and window.displays.currentIndex() == 0:
        window.displays.setCurrentIndex(
            max(0, window.displays.findData(window.screen()))
        )
    window.initial_fullscreen = fullscreen
    window.show()
    if path is not None:
        window.load(path)
    else:

        def open_initial_score() -> None:
            if window.path is None:
                window.open_score()

        QTimer.singleShot(0, open_initial_score)
    interrupted = False

    def quit_on_interrupt(signum: int, frame: object) -> None:
        nonlocal interrupted
        interrupted = True
        QTimer.singleShot(0, window.close)

    previous = signal(SIGINT, quit_on_interrupt)
    heartbeat = QTimer(window)
    heartbeat.timeout.connect(lambda: None)
    heartbeat.start(100)
    try:
        result = app.exec()
    finally:
        heartbeat.stop()
        signal(SIGINT, previous)
    return result or (130 if interrupted else int(window.startup_failed))
