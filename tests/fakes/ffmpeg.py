#!/usr/bin/env python3
"""Fake `ffmpeg`, installed on PATH by the media tests: runs the real ffmpeg, except where told to fail.

Controlled by environment variables:

  FAKE_FFMPEG_REAL     path of the real ffmpeg (required)
  FAKE_FFMPEG_FAIL_ON  when any argument contains this text, print an error and exit 1 instead
"""

import os
import sys


def main() -> int:
    trigger = os.environ.get("FAKE_FFMPEG_FAIL_ON")
    if trigger and any(trigger in argument for argument in sys.argv[1:]):
        print(f"fake ffmpeg: refusing an argument containing {trigger!r}", file=sys.stderr)
        return 1
    real = os.environ["FAKE_FFMPEG_REAL"]
    os.execv(real, [real, *sys.argv[1:]])


if __name__ == "__main__":
    sys.exit(main())
