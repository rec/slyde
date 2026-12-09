# Third-party software in standalone slyde bundles

slyde is available under the [MIT license](LICENSE). It dynamically links Qt
and Qt for Python (PySide6 and Shiboken6) under the GNU LGPL version 3 and uses
the Qt Multimedia backend with FFmpeg under the GNU LGPL version 2.1 or later.
See `licenses/` for the license texts, including GPLv3 as incorporated by
LGPLv3, and for notices from the bundled Python packages and Nuitka runtime.
`BUILD.json` identifies the build, and `BUNDLE-FILES.txt` lists its files.

## Source and notices

- [Qt 6.12.1 source archives](https://download.qt.io/official_releases/qt/6.12/6.12.1/single/)
  and [the Qt notices for third-party code](https://doc.qt.io/qt-6/licenses-used-in-qt.html).
- [Qt for Python 6.12.1 source archive](https://download.qt.io/official_releases/QtForPython/pyside6/PySide6-6.12.1-src/)
  and [Qt for Python licensing](https://doc.qt.io/qtforpython-6/licenses.html).
- [FFmpeg 9.0.2 source](https://ffmpeg.org/releases/ffmpeg-9.0.2.tar.xz),
  [Qt's FFmpeg build scripts at v6.12.1](https://code.qt.io/cgit/qt/qt5.git/tree/coin/provisioning?h=v6.12.1),
  and [Qt Multimedia's FFmpeg notices](https://doc.qt.io/qt-6/qtmultimedia-attribution-ffmpeg.html).
- [CPython sources](https://www.python.org/downloads/source/) and
  [OpenSSL sources](https://github.com/openssl/openssl/releases). See the
  interpreter versions recorded in `BUILD.json` and the accompanying license
  texts.
- The Linux archive includes ICU 73 from the Qt distribution. See the
  [ICU 73 sources](https://icu.unicode.org/download/73) and
  [ICU license and notices](licenses/ICU-73.txt).
- The Windows CPython build includes libffi 3.4.4. See the
  [libffi sources](https://github.com/libffi/libffi/releases/tag/v3.4.4) and
  [libffi license](licenses/libffi-3.4.4.txt).

## Running with modified libraries

You may replace the LGPL libraries with modified, ABI-compatible builds and
reverse engineer slyde to debug those changes. Unpack a writable copy of the
archive, build the library for the bundle's architecture, and replace the
matching dynamic library and any matching plugins in that copy. On macOS, the
libraries are under `slyde.app/Contents/MacOS`; use local ad-hoc signing for any
replacement binaries or launcher that macOS requires to be signed. On Linux and
Windows, the launcher and dynamic libraries are in `slyde.dist`, with PySide6
plugins under that directory. Preserve the existing library names and loader
paths. The application source and build instructions are also available in the
[slyde repository](https://github.com/rec/slyde).
