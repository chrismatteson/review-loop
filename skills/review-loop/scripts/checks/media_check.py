"""Check a demo video against the media bars with ffmpeg and ffprobe: one PASS/FAIL/SKIP line per check.

Usage: media_check.py VIDEO.mp4 [--manifest assets/manifest.json] [--brand .review-loop/brand.toml]
                      [--max-freeze SECONDS] [--json]

A deliverable has exactly one video stream (embedded cover art aside) and at most one audio stream; caption
tracks and chapters are welcome. With more, container FAILs and every check that would measure only one of
the streams prints `SKIP ... not run: N audio streams` (or `video streams`, see container).

Checks: container, size, resolution, manifest, loudness, true-peak, line-spread, black, freeze,
title-frame, end-frame, audio-silent. Each line reads `PASS|FAIL|SKIP <check-id> <detail>`, and a FAIL
says how to fix it. A check whose tool run fails (ffmpeg exits non-zero or times out) is a FAIL, never a PASS.
A SKIP detail starts `not run:` (no manifest, tool missing, malformed input, several video or audio
streams: nothing was verified) or `not applicable:` (silent on purpose, no narration, fewer than two
measurable lines).
The brand file only supplies the background colour the first and last frames must have (see
brand_check.py for the lookup order); the manifest supplies the narration files and the voice record.

Exit 0: no FAIL. Exit 1: at least one FAIL. Exit 2: unusable arguments (missing video, missing or non-JSON
manifest, bad brand file, bad --max-freeze). Exit 127: ffmpeg or ffprobe is not installed; every check is
printed as `SKIP ... not run:` and nothing was verified.
"""

import argparse
import json
import math
import os
import re
import shlex
import shutil
import subprocess
import sys
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

# The skill is a plain copy the user does not own: importing a sibling must not leave __pycache__ in it.
sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
import brand_check  # noqa: E402 -- this directory is put on sys.path above

CHECK_IDS = (
    "container",
    "size",
    "resolution",
    "manifest",
    "loudness",
    "true-peak",
    "line-spread",
    "black",
    "freeze",
    "title-frame",
    "end-frame",
    "audio-silent",
)
# The manifest format, defined once: --help prints it, and the media pack's MEDIA-002 names the same keys.
MANIFEST_FIELDS = {
    "audience": "string: who watches (DEMO-008; read by the reviewer)",
    "subject": "string: what the video shows (DEMO-008; read by the reviewer)",
    "voice": '{"source": "user" | "default-tts" | "none", "name": ..., "reason": ...}; '
    'reason is required unless source is "user"',
    "command": "the exact ffmpeg composite command (MEDIA-002)",
    "music": "path, or null",
    "sections": '[{"slide": path, "voiceover": path or null, ...}]; slide is the section\'s picture, '
    "an image or a capture clip; other keys are allowed",
}
VOICE_SOURCES = ("user", "default-tts", "none")
MANIFEST_FORMAT = (
    "manifest (JSON object, extra keys allowed):\n"
    + "".join(f"  {key:<9} {text}\n" for key, text in MANIFEST_FIELDS.items())
    + "Paths are relative to the directory holding the video; absolute paths are accepted."
)
MIN_BYTES = 50 * 1024
MIN_SECONDS = 5.0
# The shorter side, so portrait (1080x1920) and square (1080x1080) video pass as well as landscape.
MIN_SHORT_SIDE = 720
TARGET_LUFS = -16.0
LUFS_TOLERANCE = 1.0
MAX_TRUE_PEAK = -1.5
NORMALISE = Path(__file__).resolve().parent / "media_normalise.py"
MAX_LINE_SPREAD = 3.0
# ebur128 reports -70 LUFS when nothing passes its absolute gate, i.e. digital silence.
SILENT_LUFS = -69.0
# ebur128 needs a 0.4 s window: a shorter line always reads as silence, whatever its level.
MIN_LINE_SECONDS = 0.4
DEFAULT_MAX_FREEZE = 20.0
# Lowest luma blackdetect counts as black: a dark brand background (e.g. #111) must not be "black".
BLACK_PIXEL_THRESHOLD = 0.03
# Share of a frame's pixels that must be black for blackdetect to call the frame black (its own default).
# A brand whose background is not black keeps any black frame out of its title and end slides, so a few
# drawn pixels on a black picture (a cursor, a 32 px box) must not hide it. A black-background brand cannot
# use this: its own title slide is 98% black pixels; see check_black_and_freeze.
BLACK_PICTURE_SHARE = 0.98
MIN_BLACK_SECONDS = 1.0
FRAME_W, FRAME_H = 64, 36
# The dominant colour is found on a small decode; content (text, a box) is counted at the video's own
# resolution, where thin strokes still cover pixels. Share of pixels differing from the background,
# measured at 1920x1080 with tolerance 24: flat colour 0; a 72 px "." 0.00003 (fails); a 72 px "I"
# 0.00013 (the smallest passing case); a 28 px "Acme" 0.00022; the example's title frame 0.017.
# For a brand whose background is black, blackdetect uses the same number (pic_th = 1 - this), so
# "black" and "nothing drawn" mean the same thing there; other brands use BLACK_PICTURE_SHARE.
MIN_CONTENT_SHARE = 0.0001
# Per-channel distance from the background for a pixel to count as drawn (count_drawn_pixels).
COLOUR_TOLERANCE = 24
# Per-channel distance allowed between a decoded frame's dominant colour and the brand background.
# Looser than this lets a default-palette video pass against a dark blue brand (#0B1F33 is 19 steps from
# #1E2124 in red), so it is tighter than COLOUR_TOLERANCE. Measured over 60 colours and four encode paths
# (libx264 ultrafast, veryfast, crf 30, and an rgb24 round trip): at most 7 steps of drift per channel in
# the first measurement and 5 on ffmpeg 8.0 (ffmpeg 5 and 6 not re-measured); both committed videos
# decode 4 steps off (#1A2022 for #1E2124).
BACKGROUND_TOLERANCE = 12
# Below this channel value a frame that is not the brand background is called black, in the message only.
BLACK_FRAME_MAX_CHANNEL = 10
FRAME_OFFSET = 0.5
# Seek this much before a frame's timestamp, so rounding to a millisecond cannot step past the frame.
FRAME_SEEK_MARGIN = 0.001
TOOL_SECONDS = 600
# The usual cause: the container is as long as the audio, but the picture ends earlier.
NO_FRAME_HINT = (
    "; the picture may end before the audio, so make the video stream as long as the audio "
    "(extend the last slide, e.g. -vf tpad=stop_mode=clone:stop_duration=SECONDS) or trim the audio"
)
MAX_AUDIO_STREAMS = 1
# Keep every stream a rewrite can carry: `-map 0` keeps captions, cover art and chapters with a stable
# stream count; `-map -0:d` leaves out data tracks, because plain `-map 0` breaks on a tmcd (timecode) track,
# which ffmpeg writes again from the tag, and adds stray gpmd tracks.
KEEP_STREAMS = ("-map", "0", "-map", "-0:d")
KEPT = " ".join(KEEP_STREAMS)
FASTSTART_FIX = f"ffmpeg -i in.mp4 {KEPT} -c copy -movflags +faststart out.mp4"
ONE_AUDIO_FIX = f"ffmpeg -i in.mp4 {KEPT} -map -0:a -map 0:a:0 -c copy -movflags +faststart out.mp4"


class InputError(Exception):
    """The video or manifest cannot be used; the message says what to change."""


class ToolError(Exception):
    """ffmpeg or ffprobe failed or timed out; the message names the tool and its last stderr line."""


class ManifestShapeError(ValueError):
    """The manifest has a field of the wrong type; the message names it."""


@dataclass
class Result:
    """The outcome of one check."""

    status: str
    check: str
    detail: str


def run(
    command: list[str],
    binary: bool = False,
    *,
    cwd: Path | None = None,
    input_text: str | None = None,
    check: bool = True,
) -> subprocess.CompletedProcess[Any]:
    """Run a tool without a shell, capturing both streams; raise ToolError on a timeout or non-zero exit.

    A tool that waits for input gets `input_text`, or nothing (never the terminal). With check=False a
    non-zero exit is returned for the caller to read; a timeout still raises. A tool that cannot start
    raises OSError. subprocess.run kills and waits for the child on any exception, SystemExit included.
    """
    try:
        done = subprocess.run(
            command,
            capture_output=True,
            text=not binary,
            timeout=TOOL_SECONDS,
            check=False,
            cwd=cwd,
            input=input_text,
            stdin=None if input_text is not None else subprocess.DEVNULL,
        )
    except subprocess.TimeoutExpired as error:
        raise ToolError(f"{command[0]} did not finish within {TOOL_SECONDS} s") from error
    if check and done.returncode != 0:
        stderr = done.stderr.decode(errors="replace") if binary else done.stderr
        lines = stderr.strip().splitlines()
        raise ToolError(
            f"{command[0]} exited {done.returncode}: {lines[-1] if lines else 'no output'}"
        )
    return done


def probe(video: Path) -> dict[str, Any]:
    """Return ffprobe's JSON for the file; ToolError carries ffprobe's own message when it cannot read it."""
    done = run(
        ["ffprobe", "-v", "error", "-print_format", "json"]
        + ["-show_format", "-show_streams", str(video)]
    )
    info: dict[str, Any] = json.loads(done.stdout)
    return info


def list_top_level_boxes(video: Path) -> list[str]:
    """Return the MP4 top-level box types in file order (only the headers are read)."""
    boxes: list[str] = []
    size_total = video.stat().st_size
    with video.open("rb") as handle:
        offset = 0
        while offset + 8 <= size_total:
            handle.seek(offset)
            header = handle.read(16)
            size = int.from_bytes(header[:4], "big")
            boxes.append(header[4:8].decode("latin-1"))
            if size == 1:  # 64-bit size follows the type
                size = int.from_bytes(header[8:16], "big")
            elif size == 0:  # box runs to the end of the file
                break
            if size < 8:
                break
            offset += size
    return boxes


def measure_loudness(path: Path) -> tuple[float, float]:
    """Return (integrated LUFS, true peak dBTP) from ffmpeg's ebur128 summary.

    Raises ToolError when ffmpeg fails or prints no summary: an unmeasured file is not a silent one.
    """
    command = ["ffmpeg", "-hide_banner", "-nostats", "-i", str(path), "-vn"]
    command += ["-af", "ebur128=peak=true", "-f", "null", "-"]
    text = run(command).stderr
    summary = text.rsplit("Summary:", 1)[-1]
    integrated = re.search(r"\bI:\s+(-?[\d.]+|-inf)\s+LUFS", summary)
    peak = re.search(r"\bPeak:\s+(-?[\d.]+|-inf)\s+dBFS", summary)
    if not integrated or not peak:
        raise ToolError(f"ffmpeg printed no ebur128 loudness summary for {path}")
    return float(integrated.group(1)), float(peak.group(1))


def read_seconds(value: object, default: float) -> float:
    """Read an ffprobe time such as "1.500000"; `default` when it is missing or N/A."""
    try:
        return float(str(value))
    except ValueError:
        return default


def find_frame_on_screen(video: Path, info: dict[str, Any], at: float) -> float | None:
    """Return where to seek for the frame the viewer sees `at` seconds in, or None when the picture is over.

    ffmpeg's `-ss` stops at the first frame at or after a time; at 1 fps that is the next slide, not the one
    on screen. The frame on screen is the last one that starts at or before the moment.
    """
    origin = read_seconds(info["format"].get("start_time"), 0.0)
    moment = origin + at
    pictures = list_pictures(info)
    if pictures:
        ends = read_seconds(pictures[0].get("start_time"), 0.0) + read_seconds(
            pictures[0].get("duration"), math.inf
        )
        if moment >= ends:
            return None
    listed = run(
        ["ffprobe", "-v", "error", "-select_streams", "V:0"]
        + ["-show_entries", "packet=pts_time", "-of", "csv=p=0", str(video)]
    ).stdout
    starts = [read_seconds(line.split(",")[0], math.nan) for line in listed.splitlines()]
    earlier = [start for start in starts if start <= moment]
    if not earlier:
        # No packet times (some containers give none): seek to the time itself, as -ss does.
        return at if all(math.isnan(start) for start in starts) else None
    return max(0.0, max(earlier) - origin - FRAME_SEEK_MARGIN)


def decode_frame(
    video: Path, at: float, size: tuple[int, int] | None = None
) -> tuple[bytes, int] | None:
    """Return the RGB bytes of the frame at `at` seconds and its pixel count, or None.

    With `size` the frame is scaled to it; without, it has the video's own resolution.
    """
    scale = ["-s", f"{size[0]}x{size[1]}"] if size else []
    done = run(
        ["ffmpeg", "-v", "error", "-ss", f"{at:.3f}", "-i", str(video), "-frames:v", "1"]
        + scale
        + ["-f", "rawvideo", "-pix_fmt", "rgb24", "-"],
        binary=True,
    )
    data: bytes = done.stdout
    if not data or len(data) % 3 != 0 or (size and len(data) != size[0] * size[1] * 3):
        return None
    return data, len(data) // 3


def find_dominant_colour(video: Path, at: float) -> tuple[int, int, int] | None:
    """Return the most common colour of the frame at `at` seconds, from a 64x36 decode."""
    decoded = decode_frame(video, at, (FRAME_W, FRAME_H))
    if decoded is None:
        return None
    data = decoded[0]
    pixels = [(data[i], data[i + 1], data[i + 2]) for i in range(0, len(data), 3)]
    # Bin to 16 levels per channel so noise and gradients do not split one background into many colours.
    bin_key = max(
        Counter((r >> 4, g >> 4, b >> 4) for r, g, b in pixels).items(), key=lambda kv: kv[1]
    )[0]
    members = [p for p in pixels if (p[0] >> 4, p[1] >> 4, p[2] >> 4) == bin_key]
    count = len(members)
    return (
        sum(p[0] for p in members) // count,
        sum(p[1] for p in members) // count,
        sum(p[2] for p in members) // count,
    )


def count_drawn_pixels(data: bytes, background: tuple[int, int, int]) -> int:
    """Count pixels of an RGB24 frame that differ from `background` by more than COLOUR_TOLERANCE.

    A Python loop over a 1080p frame takes seconds; translating each channel to 0/1 bytes and OR-ing
    the three channels as big integers takes about 0.3 s.
    """
    drawn = 0
    for channel, wanted in enumerate(background):
        table = bytes(int(abs(v - wanted) > COLOUR_TOLERANCE) for v in range(256))
        drawn |= int.from_bytes(data[channel::3].translate(table), "big")
    return drawn.bit_count()


def is_black_background(colour: str) -> bool:
    """Return True when blackdetect would count #RRGGBB as black (luma at most the threshold plus a margin).

    ffmpeg may convert RGB to luma with BT.601 or BT.709 weights, so the darker reading decides: a
    colour that is black by either is treated as black here. Measured with pix_th=0.03: #000000-#070707,
    #000033 and #000040 are black; #080808, #0A0A0A, #000060 and #200000 are not.
    """
    red, green, blue = (c / 255 for c in brand_check.parse_rgb(colour))
    bt601 = 0.299 * red + 0.587 * green + 0.114 * blue
    bt709 = 0.2126 * red + 0.7152 * green + 0.0722 * blue
    return min(bt601, bt709) <= BLACK_PIXEL_THRESHOLD + 0.005


def format_hex(colour: tuple[int, int, int]) -> str:
    """Format a colour as #RRGGBB."""
    return "#{:02X}{:02X}{:02X}".format(*colour)


def list_streams(info: dict[str, Any], kind: str) -> list[dict[str, Any]]:
    """Return the ffprobe streams of one codec_type."""
    return [s for s in info.get("streams", []) if s.get("codec_type") == kind]


def list_pictures(info: dict[str, Any]) -> list[dict[str, Any]]:
    """Return the video streams that are pictures to watch: embedded cover art is left out."""
    return [
        s for s in list_streams(info, "video") if not s.get("disposition", {}).get("attached_pic")
    ]


def check_container(video: Path, info: dict[str, Any]) -> Result:
    """One video stream, MP4 with H.264 yuv420p, at most one AAC audio stream, the index (moov) first."""
    problems: list[str] = []
    fix = ""
    formats = info["format"].get("format_name", "")
    is_mp4 = "mp4" in formats.split(",")
    if not is_mp4:
        problems.append(
            f"container is {formats}, not MP4; re-encode to MP4 (-c:v libx264 -c:a aac)"
        )
    videos = list_pictures(info)
    if not videos:
        problems.append("no video stream")
    else:
        if len(videos) > 1:
            problems.append(f"{len(videos)} video streams, need exactly one (cover art aside)")
        if videos[0].get("codec_name") != "h264":
            problems.append(
                f"video codec is {videos[0].get('codec_name')}, need H.264 (-c:v libx264)"
            )
        if videos[0].get("pix_fmt") != "yuv420p":
            problems.append(
                f"pixel format is {videos[0].get('pix_fmt')}, need yuv420p (-pix_fmt yuv420p) "
                "or some players show a black picture"
            )
    audios = list_streams(info, "audio")
    if len(audios) > MAX_AUDIO_STREAMS:
        which = ", ".join(f"0:a:{n} is {a.get('codec_name')}" for n, a in enumerate(audios))
        problems.append(
            f"{len(audios)} audio streams ({which}), need at most {MAX_AUDIO_STREAMS}; "
            "keep the one to deliver, so every audio check measures what plays"
        )
        fix = ONE_AUDIO_FIX
    for audio in audios:
        if audio.get("codec_name") != "aac":
            problems.append(f"audio codec is {audio.get('codec_name')}, need AAC (-c:a aac)")
    if is_mp4:
        boxes = list_top_level_boxes(video)
        if "moov" not in boxes or "mdat" not in boxes:
            problems.append(f"MP4 is missing moov or mdat (top-level boxes: {', '.join(boxes)})")
        elif boxes.index("moov") > boxes.index("mdat"):
            problems.append(
                "no faststart: the index (moov) comes after the media data (mdat), so the video "
                "cannot start playing before it is fully downloaded"
            )
            fix = fix or FASTSTART_FIX
    if problems:
        # One fix, last on the line; ONE_AUDIO_FIX also moves the index first.
        return Result("FAIL", "container", "; ".join(problems) + (f"; fix: {fix}" if fix else ""))
    codecs = [videos[0]["codec_name"], videos[0]["pix_fmt"]]
    codecs += [a["codec_name"] for a in audios]
    return Result("PASS", "container", f"MP4 {'/'.join(codecs)}, faststart")


def check_size(video: Path, info: dict[str, Any]) -> Result:
    """File larger than 50 KB and at least 5 s long."""
    size = video.stat().st_size
    duration = get_duration(info)
    problems = []
    if size <= MIN_BYTES:
        problems.append(
            f"file is {size} bytes, need more than {MIN_BYTES}: an empty or truncated render"
        )
    if duration < MIN_SECONDS:
        problems.append(f"duration is {duration:.1f} s, need at least {MIN_SECONDS:.0f} s")
    status = "FAIL" if problems else "PASS"
    return Result(status, "size", "; ".join(problems) or f"{size // 1024} KB, {duration:.1f} s")


def check_resolution(info: dict[str, Any]) -> Result:
    """Check the shorter side is at least 720 px."""
    videos = list_pictures(info)
    if not videos:
        return Result("FAIL", "resolution", "no video stream")
    width, height = int(videos[0]["width"]), int(videos[0]["height"])
    if min(width, height) < MIN_SHORT_SIDE:
        return Result(
            "FAIL",
            "resolution",
            f"{width}x{height}: the shorter side is {min(width, height)} px, need at least "
            f"{MIN_SHORT_SIDE} px; render larger",
        )
    return Result("PASS", "resolution", f"{width}x{height}")


def get_duration(info: dict[str, Any]) -> float:
    """Container duration in seconds (0.0 when unknown)."""
    return float(info["format"].get("duration", 0.0))


def format_normalise_fix(video: Path) -> str:
    """Return the command that sets `video`'s levels in place, quoted so it can be pasted into a shell."""
    return shlex.join(["python3", str(NORMALISE), str(video), str(video)])


def check_loudness(video: Path, measured: tuple[float, float]) -> Result:
    """Integrated loudness within 1 LU of -16 LUFS."""
    lufs = measured[0]
    if abs(lufs - TARGET_LUFS) <= LUFS_TOLERANCE:
        return Result("PASS", "loudness", f"{lufs:.1f} LUFS")
    word = "quiet" if lufs < TARGET_LUFS else "loud"
    return Result(
        "FAIL",
        "loudness",
        f"{lufs:.1f} LUFS is too {word}; target {TARGET_LUFS:.0f} +/- {LUFS_TOLERANCE:.0f}; fix: "
        f"{format_normalise_fix(video)}",
    )


def check_true_peak(video: Path, measured: tuple[float, float]) -> Result:
    """Check the true peak is at or below -1.5 dBTP."""
    peak = measured[1]
    if peak <= MAX_TRUE_PEAK:
        return Result("PASS", "true-peak", f"{peak:.1f} dBTP, no clipping")
    clipping = " (above 0 dBTP: the audio is clipping)" if peak > 0 else ""
    return Result(
        "FAIL",
        "true-peak",
        f"{peak:.1f} dBTP exceeds {MAX_TRUE_PEAK}{clipping}; fix: {format_normalise_fix(video)}",
    )


def resolve_manifest_path(video: Path, name: str) -> Path:
    """Resolve a manifest path against the directory holding the video (absolute paths stay as they are)."""
    return video.parent / name


def list_manifest_files(manifest: dict[str, Any]) -> list[tuple[str, str]]:
    """Return (kind, path) for every slide, voiceover and music path the manifest lists.

    Raises ManifestShapeError when `sections` is not a list of objects or a path is not a string or null.
    """
    sections = manifest.get("sections", [])
    if not isinstance(sections, list) or not all(isinstance(s, dict) for s in sections):
        raise ManifestShapeError("sections must be a list of objects")
    files: list[tuple[str, str]] = []
    entries = [(f"sections[{i}]", s) for i, s in enumerate(sections)] + [("manifest", manifest)]
    for where, entry in entries:
        for kind in ("slide", "voiceover", "music"):
            if where == "manifest" and kind != "music":
                continue
            value = entry.get(kind)
            if value is not None and not isinstance(value, str):
                raise ManifestShapeError(f"{where}.{kind} must be a string or null, got {value!r}")
            if value:
                files.append((kind, value))
    return files


def find_voice_problem(manifest: dict[str, Any]) -> str | None:
    """Return what is wrong with the manifest's voice record, or None."""
    voice = manifest.get("voice")
    if not isinstance(voice, dict) or voice.get("source") not in VOICE_SOURCES:
        return f"voice.source must be one of {', '.join(VOICE_SOURCES)}"
    if voice["source"] != "user" and not str(voice.get("reason", "")).strip():
        return f'voice.reason is required when voice.source is "{voice["source"]}"'
    return None


def check_manifest(video: Path, manifest_path: Path | None, manifest: dict[str, Any]) -> Result:
    """Check the manifest has the documented shape and every slide, voiceover and music file exists."""
    if manifest_path is None:
        return Result("SKIP", "manifest", "not run: no manifest")
    try:
        files = list_manifest_files(manifest)
    except ManifestShapeError as error:
        return Result("FAIL", "manifest", f"{manifest_path}: {error}")
    problems = []
    if not any(kind in ("slide", "voiceover") for kind, _ in files):
        problems.append(
            f"no section lists a slide or voiceover (top-level keys found: {', '.join(manifest) or 'none'}); "
            "see --help for the manifest format"
        )
    voice_problem = find_voice_problem(manifest)
    if voice_problem:
        problems.append(voice_problem)
    missing = [name for _, name in files if not os.path.isfile(resolve_manifest_path(video, name))]
    if missing:
        problems.append(
            f"{len(missing)} of {len(files)} listed files do not exist: {', '.join(missing)}; "
            "rebuild the package or correct the manifest"
        )
    if problems:
        return Result("FAIL", "manifest", "; ".join(problems))
    return Result("PASS", "manifest", f"{len(files)} files listed, all present")


def check_line_spread(video: Path, manifest_path: Path | None, manifest: dict[str, Any]) -> Result:
    """Narration lines within 3 LU of each other; every listed line is measured or named."""
    if manifest_path is None:
        return Result("SKIP", "line-spread", "not run: no manifest")
    try:
        lines = [name for kind, name in list_manifest_files(manifest) if kind == "voiceover"]
    except ManifestShapeError:
        return Result("SKIP", "line-spread", "not run: the manifest is malformed, see manifest")
    voice = manifest.get("voice")
    source = voice.get("source") if isinstance(voice, dict) else None
    if not lines:
        if source in ("user", "default-tts"):
            return Result(
                "FAIL",
                "line-spread",
                f'voice.source is "{source}" but no section lists a voiceover file; '
                "list one narration file per section, or set voice.source to none with a reason",
            )
        return Result("SKIP", "line-spread", "not applicable: no narration lines listed")
    levels: dict[str, float] = {}
    short: list[str] = []
    problems: list[str] = []
    for name in lines:
        path = resolve_manifest_path(video, name)
        if not os.path.isfile(path):
            problems.append(f"{name} is listed in the manifest but does not exist")
            continue
        try:
            info = probe(path)
            measured = measure_loudness(path)
        except ToolError as error:
            problems.append(f"{name} cannot be measured: {error}")
            continue
        if get_duration(info) < MIN_LINE_SECONDS:
            short.append(name)
        elif measured[0] <= SILENT_LUFS:
            problems.append(f"line {name} is silent")
        else:
            levels[name] = measured[0]
    left_out = (
        f"; left out as shorter than {MIN_LINE_SECONDS} s: {', '.join(short)}" if short else ""
    )
    if problems:
        return Result("FAIL", "line-spread", "; ".join(problems) + left_out)
    if len(levels) < 2:
        return Result(
            "SKIP",
            "line-spread",
            f"not applicable: {len(levels)} measurable line, need two to compare{left_out}",
        )
    loudest = max(levels, key=lambda k: levels[k])
    quietest = min(levels, key=lambda k: levels[k])
    spread = levels[loudest] - levels[quietest]
    if spread > MAX_LINE_SPREAD:
        # The line furthest from the target is the one a normalise changes most; the others follow.
        furthest = max(levels, key=lambda k: abs(levels[k] - TARGET_LUFS))
        furthest_path = resolve_manifest_path(video, furthest)
        return Result(
            "FAIL",
            "line-spread",
            f"{spread:.1f} LU between {loudest} ({levels[loudest]:.1f} LUFS) and {quietest} "
            f"({levels[quietest]:.1f} LUFS), max {MAX_LINE_SPREAD:.0f}{left_out}; normalise each line the "
            f"same way, starting with {furthest} ({levels[furthest]:.1f} LUFS); fix: "
            f"{format_normalise_fix(furthest_path)}",
        )
    return Result("PASS", "line-spread", f"{spread:.1f} LU across {len(levels)} lines{left_out}")


def check_black_and_freeze(
    video: Path, max_freeze: float, backgrounds: tuple[str, ...]
) -> list[Result]:
    """No black interval of 1 s or more; no frozen interval longer than max_freeze seconds.

    `backgrounds` are the colours the brand draws the title, end and slide pictures on. Black means 98% or
    more of the picture is black, unless one of them is itself black: then its title slide (all black but
    the text) must not count, so black means everything but MIN_CONTENT_SHARE of the picture.
    """
    black_share = (
        1 - MIN_CONTENT_SHARE
        if any(is_black_background(b) for b in backgrounds)
        else BLACK_PICTURE_SHARE
    )
    filters = (
        f"blackdetect=d={MIN_BLACK_SECONDS}:pix_th={BLACK_PIXEL_THRESHOLD}:"
        f"pic_th={black_share:g},"
        f"freezedetect=n=-60dB:d={max_freeze}"
    )
    text = run(
        [
            "ffmpeg",
            "-hide_banner",
            "-nostats",
            "-i",
            str(video),
            "-an",
            "-vf",
            filters,
            "-f",
            "null",
            "-",
        ]
    ).stderr
    black = re.findall(r"black_start:([\d.]+) black_end:([\d.]+) black_duration:([\d.]+)", text)
    if black:
        start, _, length = black[0]
        black_result = Result(
            "FAIL",
            "black",
            f"{len(black)} black interval(s) of 1 s or more, first at {start} s for {length} s "
            f"({black_share * 100:g}% or more of the picture is black); a failed render or a missing slide: "
            "check the slide at that time",
        )
    else:
        black_result = Result("PASS", "black", "no black interval of 1 s or more")
    freezes = re.findall(r"freeze_start: ([\d.]+)", text)
    durations = re.findall(r"freeze_duration: ([\d.]+)", text)
    if freezes:
        length = f" for {durations[0]} s" if durations else ""
        freeze_result = Result(
            "FAIL",
            "freeze",
            f"picture frozen from {freezes[0]} s{length}, longer than {max_freeze:g} s; split the slide "
            "or add a visual change (raise --max-freeze only if the stillness is intended)",
        )
    else:
        freeze_result = Result("PASS", "freeze", f"no frozen picture longer than {max_freeze:g} s")
    return [black_result, freeze_result]


def check_frame(video: Path, info: dict[str, Any], which: str, background: str) -> Result:
    """Check the frame 0.5 s from the start or end has the brand background with something drawn on it."""
    check = f"{which}-frame"
    duration = get_duration(info)
    at = FRAME_OFFSET if which == "title" else max(0.0, duration - FRAME_OFFSET)
    frame_at = find_frame_on_screen(video, info, at)
    if frame_at is None:
        return Result("FAIL", check, f"no picture on screen at {at:.1f} s{NO_FRAME_HINT}")
    colour = find_dominant_colour(video, frame_at)
    if colour is None:
        return Result("FAIL", check, f"could not decode a frame at {at:.1f} s{NO_FRAME_HINT}")
    wanted = brand_check.parse_rgb(background)
    distance = max(abs(a - b) for a, b in zip(colour, wanted, strict=True))
    if distance > BACKGROUND_TOLERANCE:
        # Black is only a wrong colour when the brand background is not black: no separate black test.
        missing = f"; the {which} slide is missing" if max(colour) < BLACK_FRAME_MAX_CHANNEL else ""
        return Result(
            "FAIL",
            check,
            f"dominant colour {format_hex(colour)} at {at:.1f} s is not the brand background {background}"
            f"{missing}; build the frame on frames.background, "
            "else palette.background",
        )
    # A flat background passes the colour test, so also require something drawn on it.
    decoded = decode_frame(video, frame_at)
    if decoded is None:
        return Result("FAIL", check, f"could not decode a frame at {at:.1f} s{NO_FRAME_HINT}")
    data, pixel_count = decoded
    if count_drawn_pixels(data, wanted) / pixel_count < MIN_CONTENT_SHARE:
        return Result(
            "FAIL",
            check,
            f"frame at {at:.1f} s is only the background colour: no title/end content; "
            f"draw the {which} text on the {which} slide",
        )
    return Result(
        "PASS", check, f"dominant colour {format_hex(colour)} matches background {background}"
    )


def check_audio_silent(has_sound: bool, manifest: dict[str, Any]) -> Result:
    """Check that a video without audible audio has a recorded reason in the manifest."""
    if has_sound:
        return Result("PASS", "audio-silent", "audio is audible")
    voice = manifest.get("voice")
    if not isinstance(voice, dict):
        voice = {}
    if voice.get("source") == "none" and str(voice.get("reason", "")).strip():
        return Result("PASS", "audio-silent", f"silent on purpose: {voice['reason']}")
    return Result(
        "FAIL",
        "audio-silent",
        "no audible audio and the manifest does not say why; add narration, or set voice.source to "
        '"none" with a non-empty voice.reason in assets/manifest.json (see the voice order in the '
        "media pack)",
    )


def load_manifest(video: Path, explicit: Path | None) -> tuple[Path | None, dict[str, Any]]:
    """Return the manifest path and contents (default: assets/manifest.json beside the video)."""
    path = explicit or video.parent / "assets" / "manifest.json"
    if not os.path.isfile(path):
        if explicit:
            raise InputError(f"manifest {explicit} does not exist")
        return None, {}
    try:
        manifest = json.loads(path.read_text())
    except (OSError, ValueError, RecursionError) as error:  # RecursionError: a deeply nested file
        raise InputError(f"manifest {path} cannot be read as JSON: {error}") from error
    if not isinstance(manifest, dict):
        raise InputError(f"manifest {path} must be a JSON object")
    return path, manifest


def attempt(
    ids: tuple[str, ...], check: Callable[..., Result | list[Result]], *args: Any
) -> list[Result]:
    """Run a check that uses ffmpeg; a failed tool run becomes a FAIL for each of its ids."""
    try:
        found = check(*args)
        return found if isinstance(found, list) else [found]
    except ToolError as error:
        return [Result("FAIL", i, f"could not run: {error}") for i in ids]


def run_checks(
    video: Path,
    manifest_path: Path | None,
    manifest: dict[str, Any],
    background: str,
    black_backgrounds: tuple[str, ...],
    max_freeze: float,
) -> list[Result]:
    """Run every check, in the order of CHECK_IDS."""
    try:
        info = probe(video)
    except ToolError as error:
        unreadable = (
            f"ffprobe cannot read the file as media (empty, truncated or not a video?): {error}"
        )
        return [
            Result("FAIL", c, unreadable if c == "container" else "unreadable file")
            for c in CHECK_IDS
        ]
    pictures, audios = len(list_pictures(info)), len(list_streams(info, "audio"))

    def skip_for_streams(ids: tuple[str, ...], count: int, kind: str) -> list[Result]:
        # The container check names the problem; a check that would measure only one of them stays unrun.
        why = f"not run: {count} {kind} streams, see container"
        return [Result("SKIP", i, why) for i in ids]

    several_pictures = pictures > 1
    results = [check_container(video, info), check_size(video, info)]
    if several_pictures:
        results += skip_for_streams(("resolution",), pictures, "video")
    else:
        results.append(check_resolution(info))
    results.append(check_manifest(video, manifest_path, manifest))
    if audios > MAX_AUDIO_STREAMS:
        results += skip_for_streams(("loudness", "true-peak"), audios, "audio")
        sound = skip_for_streams(("audio-silent",), audios, "audio")[0]
    elif not audios:
        why = "not applicable: no audio stream, see audio-silent"
        results += [Result("SKIP", "loudness", why), Result("SKIP", "true-peak", why)]
        sound = check_audio_silent(False, manifest)
    else:
        try:
            measured = measure_loudness(video)
        except ToolError as error:
            results += [
                Result("FAIL", i, f"could not run: {error}") for i in ("loudness", "true-peak")
            ]
            sound = Result("FAIL", "audio-silent", f"could not run: {error}")
        else:
            if measured[0] > SILENT_LUFS:
                results += [check_loudness(video, measured), check_true_peak(video, measured)]
                sound = check_audio_silent(True, manifest)
            else:
                why = "not applicable: no audible audio, see audio-silent"
                results += [Result("SKIP", "loudness", why), Result("SKIP", "true-peak", why)]
                sound = check_audio_silent(False, manifest)
    results.append(check_line_spread(video, manifest_path, manifest))
    if several_pictures:
        results += skip_for_streams(
            ("black", "freeze", "title-frame", "end-frame"), pictures, "video"
        )
    else:
        results += attempt(
            ("black", "freeze"), check_black_and_freeze, video, max_freeze, black_backgrounds
        )
        for which in ("title", "end"):
            results += attempt((f"{which}-frame",), check_frame, video, info, which, background)
    results.append(sound)
    return results


def parse_max_freeze(text: str) -> float:
    """Parse --max-freeze: a positive, finite number of seconds (ffmpeg's freezedetect rejects the rest)."""
    try:
        seconds = float(text)
    except ValueError:
        seconds = math.nan
    if not math.isfinite(seconds) or seconds <= 0:
        raise InputError(f"--max-freeze must be a positive number of seconds, got {text!r}")
    return seconds


def main() -> int:
    """Parse arguments, run the checks, print the results and return the exit code."""
    parser = argparse.ArgumentParser(
        description=__doc__,
        epilog=MANIFEST_FORMAT,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("video", type=Path)
    parser.add_argument(
        "--manifest", type=Path, help="default: assets/manifest.json beside the video"
    )
    parser.add_argument(
        "--brand", type=Path, help="default: .review-loop/brand.toml, else the template"
    )
    # Parsed by parse_max_freeze, not argparse, so a bad value is one stderr line and exit 2 like the others.
    parser.add_argument("--max-freeze", default=str(DEFAULT_MAX_FREEZE), metavar="SECONDS")
    parser.add_argument("--json", action="store_true", help="print the results as JSON")
    args = parser.parse_args()
    try:
        max_freeze = parse_max_freeze(args.max_freeze)
    except InputError as error:
        print(f"media_check: {error}", file=sys.stderr)
        return 2

    # Arguments are validated before the tools are looked for, so a wrong path is exit 2 on every machine.
    try:
        if not os.path.isfile(args.video):
            raise InputError(f"video {args.video} does not exist")
        manifest_path, manifest = load_manifest(args.video, args.manifest)
        brand, _ = brand_check.load_brand(brand_check.find_brand_file(args.brand))
    except (InputError, brand_check.BrandError) as error:
        print(f"media_check: {error}", file=sys.stderr)
        return 2
    if not shutil.which("ffmpeg") or not shutil.which("ffprobe"):
        results = [
            Result("SKIP", c, "not run: ffmpeg/ffprobe not installed; install ffmpeg")
            for c in CHECK_IDS
        ]
        code = 127
    else:
        background = brand["frames"]["background"]
        # Slides use palette.background, the title and end frames frames.background.
        slide_colours = (background, brand["palette"]["background"])
        results = run_checks(
            args.video, manifest_path, manifest, background, slide_colours, max_freeze
        )
        code = 1 if any(r.status == "FAIL" for r in results) else 0
    if args.json:
        print(json.dumps({"exit": code, "checks": [vars(r) for r in results]}, indent=2))
    else:
        for r in results:
            print(f"{r.status} {r.check} {r.detail}")
    return code


if __name__ == "__main__":
    sys.exit(main())
