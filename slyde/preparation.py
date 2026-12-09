"""Run package verification and still decoding in an interruptible process."""

import subprocess
import sys
from contextlib import ExitStack, closing
from dataclasses import asdict
from fractions import Fraction
from json import dumps, loads
from pathlib import Path
from shutil import rmtree
from tempfile import mkdtemp
from threading import Event

from reccy.runtime.assets import AssetCacheError
from ufor.slideshow import SlideshowScore

from .media import MAX_PIXELS, PreparedShow, load_slide, prepare_show

# isort: split
from PySide6.QtCore import QCoreApplication
from PySide6.QtGui import QImage

from .audio import AccompanimentSource, PCMSource
from .captions import CaptionCue, Captions
from .video import VideoSource

WORKER_FLAG = '--slyde-prepare-worker'
REAP_TIMEOUT = 0.75


class Preparation:
    def __init__(
        self,
        path: Path,
        executable: Path | None,
        *,
        score: Path | None = None,
        item: str = '',
    ) -> None:
        self.directory: Path | None = Path(mkdtemp(prefix='slyde-prepare-')).resolve()
        command = (
            [str(executable)]
            if executable is not None
            else [sys.executable, '-m', 'slyde.cli']
        )
        try:
            self.process = subprocess.Popen(
                [
                    *command,
                    WORKER_FLAG,
                    str(self.directory),
                    str(path),
                    str(score) if score is not None else '',
                    item,
                ],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                creationflags=subprocess.CREATE_NO_WINDOW
                if sys.platform == 'win32'
                else 0,
            )
        except OSError:
            rmtree(self.directory)
            raise

    def ready(self) -> bool:
        return self.process.poll() is not None

    def close(self) -> None:
        if self.directory is None:
            return
        if not self.ready():
            self.process.kill()
            try:
                self.process.wait(timeout=REAP_TIMEOUT)
            except subprocess.TimeoutExpired as error:
                raise OSError(
                    'Media preparation did not stop after termination'
                ) from error
        rmtree(self.directory)
        self.directory = None

    def take_show(self) -> PreparedShow:
        directory, document = self._result()
        score = SlideshowScore.model_validate_json(
            (directory / 'score.json').read_bytes()
        )
        images = {
            name: _read_image(directory, data)
            for name, data in document['images'].items()
        }
        videos = {
            name: VideoSource(
                directory / data['path'],
                Fraction(data['start_us']),
                Fraction(data['end_us']),
            )
            for name, data in document['videos'].items()
        }
        captions = [
            Captions(
                track['language'],
                tuple(
                    CaptionCue(
                        Fraction(c['start_us']), Fraction(c['end_us']), c['text']
                    )
                    for c in track['cues']
                ),
            )
            for track in document['captions']
        ]
        audio = None
        if (data := document['audio']) is not None:
            fields = data['pcm']
            pcm = PCMSource(
                directory / fields['path'],
                fields['rate'],
                fields['channels'],
                fields['byte_width'],
                fields['frames'],
            )
            audio = AccompanimentSource(pcm, data['first_frame'], data['end_frame'])
        leases = ExitStack()
        leases.callback(rmtree, directory)
        self.directory = None
        return PreparedShow(score, images, videos, captions, audio, leases, directory)

    def take_image(self) -> QImage:
        directory, document = self._result()
        return _read_image(directory, document['image'])

    def _result(self) -> tuple[Path, dict]:
        directory = self.directory
        assert directory is not None and self.process.returncode is not None
        if self.process.returncode:
            error = directory / 'error.txt'
            detail = (
                error.read_text(encoding='utf-8')
                if error.is_file()
                else (f'Media preparation exited with status {self.process.returncode}')
            )
            raise ValueError(detail)
        return directory, loads((directory / 'result.json').read_bytes())


def worker_main(arguments: list[str]) -> int:
    directory, source, score, item = arguments
    workspace = Path(directory)
    app = QCoreApplication(['slyde media preparation'])
    try:
        if score:
            prepared_score = SlideshowScore.model_validate_json(
                Path(score).read_bytes()
            )
            slide = next(s for s in prepared_score.body.items if s.name == item)
            asset = next(a for a in prepared_score.body.assets if a.name == slide.asset)
            image = load_slide(Path(source).parent, asset, slide, scratch=workspace)
            document = {'image': _write_image(workspace, 0, image)}
        else:
            with closing(
                prepare_show(Path(source), Event(), storage=workspace)
            ) as prepared:
                (workspace / 'score.json').write_text(
                    prepared.score.model_dump_json(), encoding='utf-8'
                )
                audio = None
                if prepared.audio is not None:
                    audio = asdict(prepared.audio)
                    audio['pcm']['path'] = prepared.audio.pcm.path.relative_to(
                        workspace
                    ).as_posix()
                document = {
                    'audio': audio,
                    'videos': {
                        n: {
                            'path': v.path.relative_to(workspace).as_posix(),
                            'start_us': str(v.start_us),
                            'end_us': str(v.end_us),
                        }
                        for n, v in prepared.videos.items()
                    },
                    'captions': [asdict(c) for c in prepared.captions],
                    'images': {
                        name: _write_image(workspace, i, image)
                        for i, (name, image) in enumerate(prepared.images.items())
                    },
                }
        (workspace / 'result.json').write_text(
            dumps(document, default=str), encoding='utf-8'
        )
        return 0
    except (OSError, ValueError, AssetCacheError) as error:
        (workspace / 'error.txt').write_text(str(error), encoding='utf-8')
        return 1
    finally:
        app.quit()


def _write_image(directory: Path, index: int, image: QImage) -> dict[str, int]:
    pixels = image.convertToFormat(QImage.Format.Format_RGBA8888)
    if pixels.isNull():
        raise ValueError('Decoded image could not be converted to RGBA')
    (directory / f'frame-{index}.rgba').write_bytes(bytes(pixels.constBits()))
    return {'index': index, 'width': pixels.width(), 'height': pixels.height()}


def _read_image(directory: Path, info: dict[str, int]) -> QImage:
    width, height = info['width'], info['height']
    if width <= 0 or height <= 0 or width * height > MAX_PIXELS:
        raise ValueError('Prepared image has invalid dimensions')
    path = directory / f'frame-{info["index"]}.rgba'
    size = 4 * width * height
    with path.open('rb') as stream:
        pixels = stream.read(size + 1)
    if len(pixels) != size:
        raise ValueError('Prepared image has an invalid byte length')
    return QImage(
        pixels, width, height, 4 * width, QImage.Format.Format_RGBA8888
    ).copy()
