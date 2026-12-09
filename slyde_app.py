"""Entrypoint used by the standalone Qt bundle."""

import sys
from pathlib import Path

from slyde.cli import main

if __name__ == '__main__':
    entry = Path(sys.argv[0]).absolute()
    sys.exit(main(entry if entry.suffix.lower() != '.py' else None))
