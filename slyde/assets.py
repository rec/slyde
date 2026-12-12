"""Open sealed assets from one local slideshow package."""

from collections.abc import Generator
from contextlib import contextmanager, nullcontext
from pathlib import Path
from tempfile import TemporaryDirectory, mkdtemp

from reccy.runtime.assets import (
    AssetStore,
    MediaKind,
    ObjectIdentity,
    SourceKind,
    source_fingerprint,
)
from reccy.runtime.file_assets import open_file_asset
from ufor.assets import Asset, RelativeFileLocation
from ufor.codec import parse_score
from ufor.slideshow import SlideshowScore
from ufor.slideshow_playback import evaluate_slideshow

MAX_IMAGE_BYTES = 32 * 1024 * 1024
MAX_SCORE_BYTES = 16 * 1024 * 1024


def read_show(path: Path) -> SlideshowScore:
    return read_show_source(path)[0]


def read_show_source(path: Path) -> tuple[SlideshowScore, bytes]:
    """Return the exact bytes parsed as the score."""
    with path.open('rb') as stream:
        data = stream.read(MAX_SCORE_BYTES + 1)
    if len(data) > MAX_SCORE_BYTES:
        raise ValueError('Slideshow score exceeds 16 MiB')
    suffix = path.suffix.lower()
    if suffix not in ('.json', '.toml'):
        raise ValueError('Choose a JSON or TOML slideshow score')
    score = parse_score(data.decode('utf-8'), 'json' if suffix == '.json' else 'toml')
    if not isinstance(score, SlideshowScore):
        raise ValueError('Expected a uFor slideshow score')
    evaluate_slideshow(score.body, [], 0)
    return score, data


@contextmanager
def verified_asset_path(
    root: Path,
    asset: Asset,
    maximum_bytes: int,
    media_kind: MediaKind,
    *,
    storage: Path | None = None,
    scratch: Path | None = None,
) -> Generator[Path]:
    """Lease a verified package snapshot for the full lifetime of a decoder."""
    if not isinstance(asset.location, RelativeFileLocation):
        raise ValueError('Playback requires a relative-file asset')
    content = asset.content
    if content is None or content.sha256 is None or content.byte_length is None:
        raise ValueError('Asset needs a sealed SHA-256 and byte length')
    expected = ObjectIdentity(sha256=content.sha256, length=content.byte_length)
    source_key = source_fingerprint(
        asset.location.model_dump(mode='json'), {'root': str(root)}, expected, {}
    )
    directory_scope = (
        # Windows serializes leases within a store. Each retained snapshot
        # gets a private store owned by the show workspace.
        nullcontext(mkdtemp(prefix='asset-', dir=storage))
        if storage is not None
        else TemporaryDirectory(prefix='slyde-asset-', dir=scratch)
    )
    with directory_scope as directory:
        store = AssetStore(Path(directory), credential_scope='local-package')
        with open_file_asset(
            store,
            root,
            asset.location.path,
            expected,
            source_key=source_key,
            source_kind=SourceKind.local_file,
            trusted_immutable=False,
            maximum_bytes=maximum_bytes,
            media_kind=media_kind,
        ):
            yield store.object_path(expected)
