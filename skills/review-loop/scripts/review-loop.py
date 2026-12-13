#!/usr/bin/env python3
"""The review-loop command: `python3 <skill>/scripts/review-loop.py <subcommand>`.

The `review_loop` package sits beside this file, so this file's directory goes first on sys.path itself.
Python would do that for a plain `python3 script.py`, but not under `python3 -I` (isolated mode), which
drops the script's directory; with this line the command works either way, from any directory. The hyphen
keeps this script from being imported in the package's place.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from review_loop.cli import main  # noqa: E402 -- the path line above must run first (python3 -I)

if __name__ == "__main__":
    sys.exit(main())
