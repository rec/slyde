"""Verify and decode the still-image playback profile."""

from math import ceil, floor
from pathlib import Path
from threading import Event

from reccy.runtime.assets import AssetCacheError, MediaKind
from ufor.assets import Asset
from ufor.slideshow import Fit, Slide, SlideshowScore, VisualKind

from .assets import MAX_IMAGE_BYTES, read_show, verified_asset_path

# Initialize the score models before Shiboken installs its import hooks.
# isort: split
from PySide6.QtCore import QRectF
from PySide6.QtGui import QImage, QImageReader, QTransform

MAX_DIMENSION = 8192
MAX_PIXELS = 16_000_000


def prepare_show(
    path: Path, cancelled: Event
) -> tuple[SlideshowScore, dict[str, QImage]]:
    score = read_show(path)
    if score.body.accompaniment is not None or score.body.captions:
        raise ValueError('This player cannot prepare accompaniment or captions yet')
    images: dict[str, QImage] = {}
    assets = {a.name: a for a in score.body.assets}
    for index, slide in enumerate(score.body.items):
        if cancelled.is_set():
            break
        if slide.visual_kind == VisualKind.video:
            raise ValueError(f'{slide.name}: this player cannot prepare video yet')
        image = load_slide(path.parent, assets[slide.asset], slide)
        if index < 2:
            images[slide.name] = image
    return score, images


def load_slide(root: Path, asset: Asset, slide: Slide) -> QImage:
    try:
        with verified_asset_path(root, asset, MAX_IMAGE_BYTES, MediaKind.image) as path:
            image = _decode(path, asset.encoding)
    except (OSError, ValueError, AssetCacheError) as error:
        raise ValueError(f'{slide.name} (asset {asset.name}): {error}') from error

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
