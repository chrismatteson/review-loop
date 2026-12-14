#!/usr/bin/env python3
"""Fake `ffmpeg`, installed on PATH by the media tests: runs the real ffmpeg, except where told to fail.

Controlled by environment variables:

  FAKE_FFMPEG_REAL     path of the real ffmpeg (required)
  FAKE_FFMPEG_FAIL_ON  when any argument contains this text, print an error and exit 1 instead
  FAKE_FFMPEG_HANG_ON  when any argument contains this text, write this process's pid to the file named
                       by FAKE_FFMPEG_PID_FILE and then wait, so a test can signal the caller mid-build
"""

import os
import sys
import time
from pathlib import Path


def main() -> int:
    trigger = os.environ.get("FAKE_FFMPEG_FAIL_ON")
    if trigger and any(trigger in argument for argument in sys.argv[1:]):
        print(f"fake ffmpeg: refusing an argument containing {trigger!r}", file=sys.stderr)
        return 1
    hang = os.environ.get("FAKE_FFMPEG_HANG_ON")
    if hang and any(hang in argument for argument in sys.argv[1:]):
        Path(os.environ["FAKE_FFMPEG_PID_FILE"]).write_text(str(os.getpid()))
        time.sleep(300)
        return 1
    real = os.environ["FAKE_FFMPEG_REAL"]
    os.execv(real, [real, *sys.argv[1:]])


if __name__ == "__main__":
    sys.exit(main())
