"""Launch the standalone application without its development environment."""

import os
import sys
from pathlib import Path
from plistlib import load
from subprocess import run
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]


def main(dist: Path = ROOT / 'dist') -> int:
    if sys.platform == 'darwin':
        contents = dist / 'slyde.app' / 'Contents'
        with (contents / 'Info.plist').open('rb') as file:
            executable = contents / 'MacOS' / load(file)['CFBundleExecutable']
    elif sys.platform == 'win32':
        executable = dist / 'slyde.dist' / 'slyde_app.exe'
    else:
        executable = dist / 'slyde.dist' / 'slyde_app.bin'
    if not executable.is_file():
        sys.exit(f'slyde bundle executable does not exist: {executable}')
    fixtures = ROOT / 'test' / 'fixtures'
    env = os.environ.copy()
    for name in ('VIRTUAL_ENV', 'PYTHONPATH', 'QT_PLUGIN_PATH', 'QT_QPA_PLATFORM'):
        env.pop(name, None)
    env['PATH'] = os.defpath
    with TemporaryDirectory(prefix='slyde-bundle-check-') as directory:
        checks = (
            ['check', str(fixtures / 'probe.json')],
            [
                'probe',
                str(fixtures / 'probe.png'),
                str(fixtures / 'probe.mp4'),
                str(fixtures / 'probe.wav'),
            ],
        )
        for arguments in checks:
            result = run(
                [str(executable), *arguments],
                env=env,
                cwd=directory,
                timeout=45,
                check=False,
            )
            if result.returncode:
                return result.returncode
    return 0


if __name__ == '__main__':
    sys.exit(main())
