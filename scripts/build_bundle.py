"""Build a standalone slyde bundle with the locked deployment tools."""

import os
import sys
from pathlib import Path
from subprocess import run

ROOT = Path(__file__).resolve().parents[1]


if __name__ == '__main__':
    env = os.environ.copy()
    env.setdefault('NUITKA_CACHE_DIR', str(ROOT / 'build' / 'nuitka-cache'))
    result = run(
        [
            'pyside6-deploy',
            '--force',
            '--no-install',
            '--extra-modules=QtMultimedia',
            'slyde_app.py',
        ],
        env=env,
        cwd=ROOT,
        check=False,
    )
    sys.exit(result.returncode)
