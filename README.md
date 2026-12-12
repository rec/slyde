# slyde

slyde opens sealed local image and video shows written in the uFor slideshow
format. It uses uFor's Python evaluator as the source of truth for advance,
Hold, navigation, transitions, and logical run observations.

```sh
uv sync --frozen --no-editable
uv run --no-sync slyde check path/to/show.toml
uv run --no-sync slyde play path/to/show.toml
uv run --no-sync slyde
```

Use the locked checkout for this milestone. It pins the uFor revision that
provides the playback evaluator.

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

Each referenced asset must have a relative location, byte length, and SHA-256.
Preparation verifies and decodes each used PNG or JPEG. It keeps two images
in the ready preview and loads subsequent images on one background worker.
Per-image limits are 32 MiB encoded, 8,192 pixels on either axis, and 16 million
decoded pixels. Rendering applies EXIF orientation, normalized crop,
authored clockwise rotation, and contain/cover/stretch fitting, in that order.
The presentation background is black. [Qt image decoder](https://doc.qt.io/qtforpython-6/PySide6/QtGui/QImageReader.html)

Video uses one seekable H.264 track per MP4, up to 1920 × 1080 (or the portrait
equivalent) and a declared 60 fps. Source ranges are half-open in the score
timebase. Preparation seeks within the verified snapshot to check both ends of
each range. slyde applies video orientation before authored crop, rotation and
fit, and mutes embedded audio. Verified video snapshots stay available until
the show is closed or replaced. The limits are 1 GiB per video asset and 4 GiB
per show. [Qt media player](https://doc.qt.io/qtforpython-6/PySide6/QtMultimedia/QMediaPlayer.html)

Playback supports cuts, crossfades, left-to-right wipes, and
automatic, manual, or named-cue advance. Hold freezes the current overlap
until released. A show with three overlapping visuals fails preparation.
Shows support inline tracks and sealed UTF-8 WebVTT with
plain-text, non-overlapping cues. The operator can switch languages or turn
captions off. With accompaniment, captions use the PCM output position
relative to the selected source range. Otherwise they follow the authored
score position through jumps and holds. A positive offset delays the cue.
WebVTT styling, regions,
and per-cue placement are rejected. [WebVTT specification](https://www.w3.org/TR/webvtt1/)

Accompaniment uses a sealed mono or stereo PCM WAV (8–32 bits, up to 2 GiB).
The selected output device must support the PCM rate and layout. The
half-open source range includes sample frames whose timestamps fall within
it. Playback uses a separate output timeline. `continue` follows elapsed
playback, `pause` freezes during manual or cue waits, and `seek` realigns
accompaniment to the authored score position on each slide entry.
Explicit Pause freezes every policy. A lost or changed output pauses the
show before a device can be used again. [Qt PCM output](https://doc.qt.io/qtforpython-6/PySide6/QtMultimedia/QAudioSink.html)

Package preparation and on-demand image decoding run in a separate process.
Stop, show replacement, Quit, and Ctrl+C cancel its work. slyde terminates the
child and waits up to 750 ms for it before reporting a shutdown failure.
If playback reaches a still image before decoding completes, slyde keeps the
last painted frame and pauses the show clock and accompaniment until the
requested frame can be shown.

## Run reports

Use **Save Run…** to write a versioned JSON report for the current or most
recent run. **Save Previous Run…** retains one earlier run. The report includes
operator actions, logical navigation, and observations of frames painted onto
the presentation surface. It records wall elapsed ticks separately from the
playback clock, which pauses with the show. Video timestamps and processed
audio positions are included when available on a painted observation.

`slyde play SCORE --run-output PATH` saves the first run to the chosen path
when the run ends. The report is published atomically beside its destination
and cannot replace the source score. If saving fails, the report remains in
memory for a retry. The report counts observations omitted after its limit.

Save each finished run under its own name. Saving `evening.json` also
writes `evening.json.contribution.json` for `baccy archive create`.
The contribution pairs elapsed tick zero with the system clock and keeps
playback positions separate. Save the report beside or above the source
score so baccy can follow its relative assets. A score outside that tree
is listed as external. The report's model digest describes the parsed
score. The contribution measures the exact saved files.
Exact replay of what reached a physical display or speaker is a later feature.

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
uv run --no-sync python scripts/package_bundle.py
```

The bundle runs `check` on a sealed PNG and MP4 score. The backend probe
renders a PNG offscreen, seeks two concurrent H.264 decoders to
different positions, and observes at least one second of decoded 48 kHz PCM
audio. Use `slyde probe … --audio-output` to exercise PCM playback through
the default device at zero volume. The Linux workflow does this with a
virtual PulseAudio sink. The standalone check launches from a temporary directory with system
paths. Physical displays, speakers, and playback synchronization need separate
qualification. [Qt deployment](https://doc.qt.io/qtforpython-6/deployment/deployment-pyside6-deploy.html)

The archive check extracts the candidate to a fresh directory, runs the same
bundled checks, and writes the verified archive and SHA-256 file under
`dist/candidates`. The hosted qualification workflow retains these files for
each platform. The archive records its source revision and build tools in
`BUILD.json` and includes [third-party notices and source links](THIRD_PARTY.md).
The macOS bundle has no Developer ID signature or notarization.
On Windows, install the current Microsoft Visual C++ v14 x64 Redistributable
if it is missing, then run `slyde_app.exe` from `slyde.dist`.
[Microsoft runtime downloads](https://learn.microsoft.com/en-us/cpp/windows/latest-supported-vc-redist/)
