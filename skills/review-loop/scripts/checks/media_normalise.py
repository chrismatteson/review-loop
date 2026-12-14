"""Set narration or video audio to the media bars by measuring the written file: one PASS/FAIL/SKIP line.

Usage: media_normalise.py IN OUT

OUT is `.wav` (the narration line: PCM, 48 kHz) or `.mp4` (AAC at 160 kbit/s, 48 kHz, faststart; the picture,
caption tracks, cover art, chapters, tags and timecode are copied, so only the audio changes); OUT may be IN.
The bars are measured on the delivered file after encoding, so a fixed filter string cannot meet them: this
renders with a gain and a peak limiter, measures what was written with media_check.measure_loudness,
corrects, and repeats (at most MAX_PASSES). It aims tighter than media_check (+/- 0.5 LU, -1.8 dBTP), so the
check passes with room to spare.

Output: `PASS|FAIL|SKIP normalise <detail>`, with the loudness, the true peak, the number of render passes
and the filter settled on. Nothing is written to OUT until its levels are inside the goal; the file is
written beside OUT and moved into place, so a failure leaves IN and OUT as they were. When IN is inside
the goal already and OUT is IN, nothing is written; when OUT is another file of the same kind, IN is copied.

Exit 0: OUT is inside the bars. Exit 1: the bars were not reached in MAX_PASSES, or ffmpeg failed; nothing
was written. Exit 2: unusable input (IN missing, not media, no audio stream or no audible audio; more than
one audio stream, which the printed fix cuts to one; an .mp4 OUT and a stream it cannot carry, such as an
attachment or a camera data track; OUT is not .wav or .mp4; OUT's directory is missing). Exit 127: ffmpeg or
ffprobe is not installed (`SKIP ... not run:`).
"""

import argparse
import math
import os
import shutil
import signal
import sys
import tempfile
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

# The skill is a plain copy the user does not own: importing a sibling must not leave __pycache__ in it.
sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
import media_check  # noqa: E402 -- this directory is put on sys.path above

TARGET_LUFS = media_check.TARGET_LUFS
LUFS_GOAL = 0.5
PEAK_GOAL = -1.8
MAX_PASSES = 8
START_CEILING = -3.0
# alimiter accepts a linear limit from 0.0625 (-24 dB) to 1.
MIN_CEILING = -24.0
MIN_SLOPE = 0.2
SAMPLE_RATE = 48000
AAC_BITRATE = "160k"
SUFFIXES = (".wav", ".mp4")
# Data tracks ffmpeg writes again itself, by ffprobe's codec_tag_string: chapters and timecode.
REWRITTEN_DATA_TAGS = ("text", "tmcd")


@dataclass(frozen=True)
class Levels:
    """What one render does to the audio: `gain` in dB, then a peak limiter at `ceiling` dB."""

    gain: float
    ceiling: float


Measured = tuple[float, float]  # (integrated LUFS, true peak dBTP), as media_check.measure_loudness


@dataclass(frozen=True)
class Outcome:
    """Where a normalisation ended."""

    levels: Levels
    measured: Measured
    passes: int
    written: bool = True

    @property
    def filter(self) -> str:
        """The ffmpeg audio filter these levels make."""
        return build_filter(self.levels)


class BarsNotReached(Exception):
    """MAX_PASSES renders did not get the audio inside the goal; the message gives the last levels."""


def is_inside_goal(measured: Measured) -> bool:
    """Return True when the loudness and true peak meet the goal (tighter than the check's bars)."""
    return abs(measured[0] - TARGET_LUFS) <= LUFS_GOAL and measured[1] <= PEAK_GOAL


def build_filter(levels: Levels) -> str:
    """Return the ffmpeg audio filter for `levels`.

    The limit is linear: `limit=-3dB` is not accepted by every ffmpeg version, a number always is.
    """
    limit = 10 ** (max(levels.ceiling, MIN_CEILING) / 20)
    return f"volume={levels.gain:.2f}dB,alimiter=limit={limit:.4f}:level=false"


def choose_next_levels(
    levels: Levels, measured: Measured, previous: tuple[Levels, float] | None
) -> Levels:
    """Return the levels for the next pass; `previous` is the last pass's (levels, LUFS) or None.

    Adding the whole error to the gain overshoots once the limiter works, because then 1 dB more gain
    gives less than 1 LU more loudness (measured on a sharp-peaked voice: 0.2-0.6). So the gain follows
    the slope seen between the last two passes, kept between MIN_SLOPE and 1. A true peak over the goal
    lowers the limiter's ceiling by the excess plus 0.2 dB, which also moves the loudness, so the
    gain step after it is measured, not assumed.
    """
    lufs, peak = measured
    slope = 1.0
    if previous and abs(levels.gain - previous[0].gain) > 0.05:
        slope = (lufs - previous[1]) / (levels.gain - previous[0].gain)
    slope = min(1.0, max(MIN_SLOPE, slope))
    over = peak - PEAK_GOAL
    ceiling = levels.ceiling - (over + 0.2 if over > 0 else 0.0)
    return Levels(levels.gain + (TARGET_LUFS - lufs) / slope, ceiling)


def reach_bars(render: Callable[[Levels], Measured], first_levels: Levels) -> Outcome:
    """Call `render` with levels until what it wrote measures inside the goal.

    `render(levels)` writes the audio with those levels and returns what it measured on the written
    file. Raises BarsNotReached after MAX_PASSES renders.
    """
    levels = first_levels
    previous: tuple[Levels, float] | None = None
    measured: Measured = (math.nan, math.nan)
    for passes in range(1, MAX_PASSES + 1):
        measured = render(levels)
        if is_inside_goal(measured):
            return Outcome(levels, measured, passes)
        previous, levels = (levels, measured[0]), choose_next_levels(levels, measured, previous)
    raise BarsNotReached(
        f"not inside the bars after {MAX_PASSES} passes: last {measured[0]:.1f} LUFS, "
        f"{measured[1]:.1f} dBTP (goal {TARGET_LUFS:g} +/- {LUFS_GOAL:g} LUFS, at most {PEAK_GOAL:g} dBTP); "
        "the audio may be too sparse or too peaky to reach both"
    )


def build_render_command(source: Path, target: Path, levels: Levels, seconds: float) -> list[str]:
    """Return the ffmpeg command writing `source` with `levels` applied to `target` (.wav or .mp4).

    The output is cut to the input's `seconds`: the limiter delays the audio by a few milliseconds, which
    would leave it longer than the picture, and media_check samples the last frame from the end.
    """
    command = ["ffmpeg", "-y", "-v", "error", "-i", str(source)]
    command += ["-af", build_filter(levels), "-ar", str(SAMPLE_RATE), "-t", f"{seconds:.6f}"]
    if target.suffix == ".wav":
        return command + ["-vn", "-c:a", "pcm_s16le", str(target)]
    # Everything is copied, never re-encoded; the `-c:a` below then re-encodes the one audio stream.
    command += [*media_check.KEEP_STREAMS, "-c", "copy"]
    return command + ["-c:a", "aac", "-b:a", AAC_BITRATE, "-movflags", "+faststart", str(target)]


def list_uncarried_streams(info: dict[str, Any]) -> list[str]:
    """Name the streams a rewrite to MP4 would lose: any but video, audio, captions, chapters and timecode."""
    return [
        f"stream {s.get('index')} ({s.get('codec_type')}, {s.get('codec_tag_string')})"
        for s in info.get("streams", [])
        if s.get("codec_type") not in ("video", "audio", "subtitle")
        and not (s.get("codec_type") == "data" and s.get("codec_tag_string") in REWRITTEN_DATA_TAGS)
    ]


def check_input(source: Path, target: Path) -> tuple[Measured, float]:
    """Return what `source` measures and its length in seconds, or raise InputError if it is unusable."""
    if target.suffix not in SUFFIXES:
        raise media_check.InputError(f"OUT {target} must end in .wav or .mp4")
    if not target.parent.is_dir():
        raise media_check.InputError(f"the directory of OUT {target} does not exist")
    if not source.is_file():
        raise media_check.InputError(f"{source} does not exist")
    try:
        info = media_check.probe(source)
    except media_check.ToolError as error:
        raise media_check.InputError(f"{source} is not media ffprobe can read: {error}") from error
    if not media_check.list_streams(info, "audio"):
        raise media_check.InputError(f"{source} has no audio stream")
    audio_count = len(media_check.list_streams(info, "audio"))
    if audio_count > media_check.MAX_AUDIO_STREAMS:
        raise media_check.InputError(
            f"{source} has {audio_count} audio streams, and a video has at most "
            f"{media_check.MAX_AUDIO_STREAMS}; keep one first: {media_check.ONE_AUDIO_FIX}"
        )
    uncarried = list_uncarried_streams(info)
    if target.suffix == ".mp4" and uncarried:
        raise media_check.InputError(
            f"{source} has {', '.join(uncarried)}, which a rewrite to MP4 would lose; "
            "write a .wav, or take that stream out first"
        )
    measured = media_check.measure_loudness(source)
    if measured[0] <= media_check.SILENT_LUFS:
        raise media_check.InputError(f"{source} has no audible audio (it measures as silent)")
    return measured, media_check.get_duration(info)


def normalise_file(source: Path, target: Path) -> Outcome:
    """Write `source`'s audio to `target` inside the goal and return how.

    Raises media_check.InputError (unusable input), media_check.ToolError (ffmpeg failed) or
    BarsNotReached; in each case `source` and `target` are untouched and no other file is left.
    """
    first, seconds = check_input(source, target)
    if is_inside_goal(first) and source.suffix == target.suffix:
        copied = not source.samefile(target) if target.exists() else True
        if copied:
            copy_atomically(source, target)
        return Outcome(Levels(0.0, 0.0), first, 0, written=copied)
    # A file made with another encoder can differ from the first guess; the loop corrects it.
    start = Levels(TARGET_LUFS - first[0], START_CEILING)
    handle, name = tempfile.mkstemp(dir=target.parent, prefix=".normalise-", suffix=target.suffix)
    os.close(handle)
    scratch = Path(name)
    try:

        def render(levels: Levels) -> Measured:
            media_check.run(build_render_command(source, scratch, levels, seconds))
            return media_check.measure_loudness(scratch)

        outcome = reach_bars(render, start)
        scratch.replace(target)
    finally:
        scratch.unlink(missing_ok=True)
    return outcome


def copy_atomically(source: Path, target: Path) -> None:
    """Copy `source` to `target` through a file beside `target`, so a failed copy leaves no half file."""
    handle, name = tempfile.mkstemp(dir=target.parent, prefix=".normalise-", suffix=target.suffix)
    os.close(handle)
    scratch = Path(name)
    try:
        shutil.copyfile(source, scratch)
        scratch.replace(target)
    finally:
        scratch.unlink(missing_ok=True)


def format_outcome(outcome: Outcome) -> str:
    """Return the one `PASS` line for a finished normalisation."""
    lufs, peak = outcome.measured
    levels = f"{lufs:.1f} LUFS, {peak:.1f} dBTP"
    if outcome.passes == 0:
        what = "copied" if outcome.written else "nothing written"
        return f"PASS normalise {levels}: already inside the bars, {what}"
    passes = f"{outcome.passes} pass" + ("" if outcome.passes == 1 else "es")
    return f"PASS normalise {levels} after {passes}, filter {outcome.filter}"


def exit_on_signal(signum: int, _frame: Any) -> None:
    """Turn SIGTERM or SIGHUP into SystemExit, so `finally` removes the scratch file and ffmpeg is killed."""
    raise SystemExit(128 + signum)


def main() -> int:
    """Parse arguments, normalise, print the result line and return the exit code."""
    # Without this, SIGTERM and SIGHUP end Python at once: the render's ffmpeg keeps running and
    # the `.normalise-*` file stays beside OUT. This is the same small handler as ux_render.py's.
    for signum in (signal.SIGTERM, signal.SIGHUP):
        signal.signal(signum, exit_on_signal)
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("source", metavar="IN", type=Path)
    parser.add_argument("target", metavar="OUT", type=Path)
    args = parser.parse_args()
    if not shutil.which("ffmpeg") or not shutil.which("ffprobe"):
        print("SKIP normalise not run: ffmpeg/ffprobe not installed; install ffmpeg")
        return 127
    try:
        outcome = normalise_file(args.source, args.target)
    except media_check.InputError as error:
        print(f"media_normalise: {error}", file=sys.stderr)
        return 2
    except (media_check.ToolError, BarsNotReached) as error:
        print(f"FAIL normalise {error}; {args.source} and {args.target} were not changed")
        return 1
    print(format_outcome(outcome))
    return 0


if __name__ == "__main__":
    sys.exit(main())
