# slyde

slyde opens sealed local still-image shows written in the uFor slideshow
format. It uses uFor's Python evaluator as the source of truth for advance,
Hold, navigation, and logical run observations.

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
pause/resume, B to toggle blackout, F for fullscreen, and Escape to leave
fullscreen. Stop returns to Ready. Play starts a new run after completion.
`play --fullscreen` opens fullscreen when ready. `--display` selects a
zero-based screen index.

Each referenced PNG or JPEG must have a relative location, byte length, and
SHA-256. Preparation verifies and decodes each used image. It keeps two images
in the ready preview and loads subsequent images on one background worker.
Per-image limits are 32 MiB encoded, 8,192 pixels on either axis, and 16 million
decoded pixels. Rendering applies EXIF orientation, normalized crop,
authored clockwise rotation, and contain/cover/stretch fitting, in that order.
The presentation background is black. [Qt image decoder](https://doc.qt.io/qtforpython-6/PySide6/QtGui/QImageReader.html)

This is the initial still-image player. It accepts cuts and automatic or
manual advance. Video, timed transitions, named-cue advance, audio, captions,
separate displays for audience and operator, and run export are future work.
The worker cancels between images. An in-progress filesystem or native
decoder operation must return before process shutdown can finish. Packaging and
decoder shutdown qualification across macOS, Windows, and Linux are pending.

## Checks

```sh
uv run --no-sync pytest -q
uv run --no-sync ruff check slyde test
uv run --no-sync ty check slyde
```
