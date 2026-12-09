# slyde

slyde opens sealed local still-image shows written in the uFor slideshow
format. It uses uFor's Python evaluator as the source of truth for advance,
Hold, navigation, transitions, and logical run observations.

```sh
uv sync --frozen --no-editable
uv run --no-sync slyde check path/to/show.toml
uv run --no-sync slyde play path/to/show.toml
uv run --no-sync slyde
```

Use the locked checkout for this milestone. It pins the uFor revision that
provides the still-image evaluator.

Open or drop a JSON or TOML show and press **Play** when preparation completes.
The Slideshow menu also lists recently opened shows. Use
Left/Right or Page Up/Page Down to navigate, H to toggle Hold, Space to
pause/resume, B to toggle blackout, F to open or hide the fullscreen audience
window, and Escape to hide it. Select the audience display in the toolbar.
The operator window keeps its controls and current/next previews. Losing an
active audience display pauses playback and hides the audience window.
`play --fullscreen` opens fullscreen when ready. `--display` selects a
zero-based screen index. Stop returns to Ready. Play starts a new run after
completion. Use the Cues menu to send a named cue.

Each referenced PNG or JPEG must have a relative location, byte length, and
SHA-256. Preparation verifies and decodes each used image. It keeps two images
in the ready preview and loads subsequent images on one background worker.
Per-image limits are 32 MiB encoded, 8,192 pixels on either axis, and 16 million
decoded pixels. Rendering applies EXIF orientation, normalized crop,
authored clockwise rotation, and contain/cover/stretch fitting, in that order.
The presentation background is black. [Qt image decoder](https://doc.qt.io/qtforpython-6/PySide6/QtGui/QImageReader.html)

Still-image playback supports cuts, crossfades, left-to-right wipes, and
automatic, manual, or named-cue advance. Hold freezes the current overlap
until released. A show with three overlapping visuals fails preparation.
Video, audio, captions, and run export are future work.
The worker cancels between images. An in-progress filesystem or native
decoder operation must return before process shutdown can finish. Packaging and
decoder shutdown qualification across macOS, Windows, and Linux are pending.

## Checks

```sh
uv run --no-sync pytest -q
uv run --no-sync ruff check slyde test
uv run --no-sync ty check slyde
```

### Qualify a standalone build

```sh
uv sync --frozen --no-editable --group bundle
uv run --no-sync python scripts/build_bundle.py
uv run --no-sync python scripts/probe_bundle.py
```

The probe renders a PNG offscreen, seeks two concurrent H.264 decoders to
different positions, and observes at least one second of decoded 48 kHz PCM
audio. The standalone check launches from a temporary directory with system
paths. Physical displays, speakers, and playback synchronization need separate
qualification. [Qt deployment](https://doc.qt.io/qtforpython-6/deployment/deployment-pyside6-deploy.html)
