"""Verify and prepare the local visual playback profile."""

from contextlib import ExitStack
from dataclasses import dataclass
from fractions import Fraction
from math import ceil, floor
from pathlib import Path
from threading import Event

from reccy.runtime.assets import AssetCacheError, MediaKind
from ufor.assets import Asset
from ufor.slideshow import Fit, Slide, SlideshowScore, VisualKind

from .assets import MAX_IMAGE_BYTES, read_show, verified_asset_path
from .captions import Captions, prepare_captions

# Initialize the score models before Shiboken installs its import hooks.
# isort: split
from PySide6.QtCore import QRectF
from PySide6.QtGui import QImage, QImageReader, QTransform

from .audio import AccompanimentSource, prepare_pcm
from .video import VideoSource, prepare_video

MAX_DIMENSION = 8192
MAX_PIXELS = 16_000_000
MAX_VIDEO_BYTES = 1024**3
MAX_SHOW_VIDEO_BYTES = 4 * MAX_VIDEO_BYTES
MAX_AUDIO_BYTES = 2 * 1024**3


@dataclass
class PreparedShow:
    score: SlideshowScore
    images: dict[str, QImage]
    videos: dict[str, VideoSource]
    captions: list[Captions]
    audio: AccompanimentSource | None
    leases: ExitStack
    directory: Path | None = None

    def close(self) -> None:
        self.leases.close()


def prepare_show(
    path: Path, cancelled: Event, *, storage: Path | None = None
) -> PreparedShow:
    score = read_show(path)
    captions = prepare_captions(path.parent, score, scratch=storage)
    images: dict[str, QImage] = {}
    videos: dict[str, VideoSource] = {}
    video_paths: dict[str, Path] = {}
    video_bytes = 0
    assets = {a.name: a for a in score.body.assets}
    rate = score.timebase.rate
    tick_us = Fraction(rate.denominator * 1_000_000, rate.numerator)
    with ExitStack() as leases:
        audio = None
        if (accompaniment := score.body.accompaniment) is not None:
            asset = assets[accompaniment.asset]
            try:
                if asset.encoding.lower() not in ('wav', 'wave'):
                    raise ValueError('Accompaniment encoding must be PCM WAV')
                snapshot = leases.enter_context(
                    verified_asset_path(
                        path.parent,
                        asset,
                        MAX_AUDIO_BYTES,
                        MediaKind.audio,
                        storage=storage,
                    )
                )
                audio = prepare_pcm(
                    snapshot,
                    accompaniment.source_start * tick_us,
                    accompaniment.source_end * tick_us,
                )
            except (OSError, ValueError, AssetCacheError) as error:
                raise ValueError(
                    f'Accompaniment (asset {asset.name}): {error}'
                ) from error
        for index, slide in enumerate(score.body.items):
            if cancelled.is_set():
                raise ValueError('Show preparation cancelled')
            asset = assets[slide.asset]
            if slide.visual_kind == VisualKind.video:
                try:
                    if asset.encoding.lower() != 'mp4':
                        raise ValueError('Video encoding must be MP4')
                    if asset.name not in video_paths:
                        if asset.content is None or asset.content.byte_length is None:
                            raise ValueError(
                                'Video needs a sealed SHA-256 and byte length'
                            )
                        video_bytes += asset.content.byte_length
                        if video_bytes > MAX_SHOW_VIDEO_BYTES:
                            raise ValueError(
                                'Show exceeds the 4 GiB video snapshot limit'
                            )
                        video_paths[asset.name] = leases.enter_context(
                            verified_asset_path(
                                path.parent,
                                asset,
                                MAX_VIDEO_BYTES,
                                MediaKind.other,
                                storage=storage,
                            )
                        )
                    assert (
                        slide.source_start is not None and slide.source_end is not None
                    )
                    source = VideoSource(
                        video_paths[asset.name],
                        slide.source_start * tick_us,
                        slide.source_end * tick_us,
                    )
                    image = transform_visual(prepare_video(source, cancelled), slide)
                    videos[slide.name] = source
                except (OSError, ValueError, AssetCacheError) as error:
                    raise ValueError(
                        f'{slide.name} (asset {asset.name}): {error}'
                    ) from error
            else:
                image = load_slide(path.parent, asset, slide, scratch=storage)
            if index < 2:
                images[slide.name] = image
        return PreparedShow(score, images, videos, captions, audio, leases.pop_all())


def load_slide(
    root: Path, asset: Asset, slide: Slide, *, scratch: Path | None = None
) -> QImage:
    try:
        with verified_asset_path(
            root, asset, MAX_IMAGE_BYTES, MediaKind.image, scratch=scratch
        ) as path:
            image = _decode(path, asset.encoding)
    except (OSError, ValueError, AssetCacheError) as error:
        raise ValueError(f'{slide.name} (asset {asset.name}): {error}') from error
    return transform_visual(image, slide)


def transform_visual(image: QImage, slide: Slide) -> QImage:
    crop = slide.crop
    width, height = image.width(), image.height()
    left = floor(crop.x * width)
    top = floor(crop.y * height)
    right = min(width, max(left + 1, ceil((crop.x + crop.width) * width)))
    bottom = min(height, max(top + 1, ceil((crop.y + crop.height) * height)))
    if (left, top, right, bottom) != (0, 0, width, height):
        image = image.copy(left, top, right - left, bottom - top)
    if slide.rotation:
        image = image.transformed(QTransform().rotate(slide.rotation))
    return image


def image_target(image: QImage, viewport: QRectF, fit: Fit) -> QRectF:
    if fit == Fit.stretch:
        return viewport
    horizontal = viewport.width() / image.width()
    vertical = viewport.height() / image.height()
    scale = (
        min(horizontal, vertical) if fit == Fit.contain else max(horizontal, vertical)
    )
    width, height = image.width() * scale, image.height() * scale
    return QRectF(
        viewport.center().x() - width / 2,
        viewport.center().y() - height / 2,
        width,
        height,
    )


def _decode(path: Path, encoding: str) -> QImage:
    declared = 'jpeg' if encoding.lower() == 'jpg' else encoding.lower()
    if declared not in ('png', 'jpeg'):
        raise ValueError(f'Unsupported still-image encoding: {encoding}')
    reader = QImageReader(str(path))
    reader.setDecideFormatFromContent(True)
    reader.setAutoTransform(True)
    if not reader.canRead():
        raise ValueError(f'Cannot decode image: {reader.errorString()}')
    detected = bytes(reader.format().data()).decode('ascii', errors='replace').lower()
    if detected != declared:
        raise ValueError(f'Expected {declared}, detected {detected}')
    size = reader.size()
    if (
        not size.isValid()
        or not 1 <= size.width() <= MAX_DIMENSION
        or not 1 <= size.height() <= MAX_DIMENSION
        or size.width() * size.height() > MAX_PIXELS
    ):
        raise ValueError('Image exceeds the dimension or pixel limit')
    image = reader.read()
    if image.isNull():
        raise ValueError(f'Cannot decode image: {reader.errorString()}')
    return image
