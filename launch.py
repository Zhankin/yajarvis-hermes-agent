"""Run this extracted copy without importing another installed 'bridge' package."""

import sys
from pathlib import Path

if sys.version_info < (3, 9):
    raise SystemExit("Python 3.9+ required. Use the Python installed with Hermes.")
sys.path.insert(0, str(Path(__file__).resolve().parent))
from bridge.__main__ import main

if __name__ == "__main__":
    if (
        len(sys.argv) == 1
        or sys.argv[1].startswith("--")
        and sys.argv[1] not in ("--config", "--help")
    ):
        sys.argv.insert(1, "setup")
    raise SystemExit(main())
