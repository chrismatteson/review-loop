"""Build the worked-example demo video from scratch: slides, narration, composite, manifest, check.

Usage: make_demo.py [OUT_DIR] [--brand brand.toml] [--font FONT.ttf]

Needs only Python 3.11+ and ffmpeg/ffprobe (with the drawtext filter) on PATH. OUT_DIR defaults to `out/`
beside this script (git-ignored). It writes `<OUT_DIR>/schema-check-demo.mp4`, `assets/slides/`,
`assets/audio/`, `assets/manifest.json` and `CHECK.txt` (the media_check output), and exits with
media_check's exit code, so 0 means the video meets the bars.

The brand file is `--brand`, else `.review-loop/brand.toml` in the current directory, else the neutral
template shipped with the skill: no brand file is needed.
"""

import argparse
import json
import os
import re
import shlex
import shutil
import signal
import subprocess
import sys
import tempfile
import textwrap
from dataclasses import dataclass
from pathlib import Path
from typing import Any

sys.dont_write_bytecode = True
SKILL = Path(__file__).resolve().parents[3] / "skills" / "review-loop"
CHECKS = SKILL / "scripts" / "checks"
sys.path.insert(0, str(CHECKS))
import brand_check  # noqa: E402 -- the skill's checks directory is put on sys.path above
import media_check  # noqa: E402 -- imported after the sys.path insert above
import media_normalise  # noqa: E402 -- imported after the sys.path insert above

NAME = "schema-check-demo"
AUDIENCE = (
    "Analytics engineers and data team leads deciding whether to add a nightly schema check "
    "to the pipelines behind their dashboards."
)
SUBJECT = (
    "A nightly data-quality check compares each table with a saved contract (column names, "
    "types, nullability) and stops the dashboard refresh when they differ."
)
WIDTH, HEIGHT, FPS = 1920, 1080, 10
SAMPLE_RATE = 48000
# Some TTS tools (flite under ffmpeg 5) write WAVs with no channel layout, which aformat pins so the
# filter graph can negotiate one on every ffmpeg version.
MONO = "aformat=sample_fmts=fltp:channel_layouts=mono"
# Time after the narration ends before the next slide, so lines do not run together.
TAIL_SECONDS = 0.6
CONTENT_MIN_SECONDS = 5.0
SILENT_CONTENT_SECONDS = 6.0
# Average glyph width as a fraction of the font size, used to wrap before text leaves the safe margin.
# 0.6 is wider than most fonts, so lines come out a little short rather than too long.
GLYPH_WIDTH = 0.6
FONT_CANDIDATES = (
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    "/usr/share/fonts/dejavu/DejaVuSans.ttf",
    "/Library/Fonts/Arial.ttf",
    "/System/Library/Fonts/Supplemental/Arial.ttf",
    "C:/Windows/Fonts/arial.ttf",
)


@dataclass
class Slide:
    """What one section shows and says."""

    title: str
    bullets: list[str]
    voiceover: str
    kind: str = "content"  # "title", "content" or "end"


SLIDES = [
    Slide(
        "Catch schema changes before the dashboard breaks",
        ["A nightly data-quality check"],
        "A nightly data quality check catches a schema change before the dashboard breaks.",
        "title",
    ),
    Slide(
        "The problem",
        [
            "A source team renames a column on Tuesday.",
            "The dashboard query still runs, and shows empty charts.",
            "Nobody notices until the Wednesday review.",
        ],
        "A source team renames a column. The dashboard still runs, but the charts come back empty.",
    ),
    Slide(
        "The check",
        [
            "Every night the job compares each table with a saved contract.",
            "The contract lists column names, types and whether nulls are allowed.",
            "Any difference stops the run and names the column.",
        ],
        "Every night, a job compares each table with a saved contract: column names, types and "
        "nullability. Any difference stops the run and names the column.",
    ),
    Slide(
        "What you see in the morning",
        [
            "orders.customer_id is now orders.client_id.",
            "The run is marked failed and the dashboard refresh is skipped.",
            "Yesterday's numbers stay on screen, labelled as stale.",
        ],
        "In the morning, the failed run names the column that changed. The refresh is skipped, so "
        "yesterday's numbers stay on screen, marked as stale.",
    ),
    Slide(
        "What to do next",
        [
            "If the change is intended, update the contract.",
            "If not, ask the source team to revert it.",
            "Either way, the fix starts with a name, not a hunt.",
        ],
        "If the change was intended, update the contract. If not, ask the source team to revert it.",
    ),
    Slide("", [], "Nightly schema checks: find the change before your readers do.", "end"),
]


class DemoError(Exception):
    """The build cannot go on; the message says why and main prints it as one `make_demo:` line."""


def run(command: list[str], check: bool = True, **kwargs: Any) -> subprocess.CompletedProcess[str]:
    """Run a tool through media_check.run; a failure stops the build with the tool's own message.

    With check=False a non-zero exit is returned for the caller to read.
    """
    try:
        return media_check.run(command, check=check, **kwargs)
    except media_check.ToolError as error:
        raise DemoError(f"{error} (command: {shlex.join(command)})") from error
    except OSError as error:
        raise DemoError(f"cannot run {command[0]}: {error}") from error


def require_ffmpeg() -> None:
    """Stop with a clear message when ffmpeg, ffprobe or drawtext is missing."""
    for tool in ("ffmpeg", "ffprobe"):
        if not shutil.which(tool):
            raise DemoError(f"{tool} not found on PATH; install ffmpeg (https://ffmpeg.org)")
    filters = run(["ffmpeg", "-hide_banner", "-filters"]).stdout
    if not re.search(r"\bdrawtext\b", filters):
        raise DemoError(
            "this ffmpeg was built without the drawtext filter (needs libfreetype); "
            "install a full ffmpeg build, e.g. from your package manager or https://ffmpeg.org"
        )


def find_font(family: str, explicit: Path | None) -> str | None:
    """Return a font file for the brand's first family, or None to let ffmpeg use its default font."""
    if explicit:
        if not explicit.is_file():
            raise DemoError(f"--font {explicit} does not exist")
        return str(explicit)
    first = family.split(",")[0].strip()
    if shutil.which("fc-match"):
        # fc-match always answers; when the family is not installed it names the closest installed font.
        found = run(["fc-match", "-f", "%{file}", first], check=False).stdout.strip()
        if found and Path(found).is_file():
            return found
    return next((c for c in FONT_CANDIDATES if Path(c).is_file()), None)


def describe_default_font(family: str) -> str:
    """Return the note for a build where find_font found no file: how ffmpeg's drawtext picks the font."""
    if not shutil.which("fc-match"):
        reason = "fc-match not found"
    else:
        reason = f"fc-match names no font file for {family.split(',')[0].strip()!r}"
    return f"{reason}; ffmpeg's drawtext chooses the font through fontconfig (pass --font to choose one)"


def quote_filter_path(path: str) -> str:
    """Quote a path for use as a filter option value."""
    if "'" in path:
        raise DemoError(f"a quote in the path {path} cannot be used in an ffmpeg filter")
    return "'" + path.replace("\\", "/").replace(":", "\\:") + "'"


def format_ffmpeg_colour(value: str) -> str:
    """Convert #RRGGBB to the 0xRRGGBB form ffmpeg filters accept."""
    return "0x" + value[1:]


def wrap(text: str, size_px: int, width_px: int, measure: int) -> str:
    """Wrap text to the narrower of the brand's measure and what fits in width_px."""
    chars = max(10, min(measure, int(width_px / (size_px * GLYPH_WIDTH))))
    return "\n".join(textwrap.wrap(text, chars))


class Renderer:
    """Draws slides with ffmpeg's color source and drawtext from the brand's palette, type and spacing."""

    def __init__(self, brand: dict[str, dict[str, Any]], font: str | None, out: Path) -> None:
        """Keep the brand, the font file (or None for ffmpeg's default) and the package directory."""
        self.brand, self.font, self.out = brand, font, out
        self.palette = brand["palette"]
        self.type = brand["type"]
        self.margin = int(brand["spacing"]["safe_margin_px"])
        self.measure = int(brand["spacing"]["max_measure_chars"])
        self.title_bg = brand["frames"]["background"]

    def draw_text(self, name: str, text: str, size: int, colour_hex: str, x: int, y: int) -> str:
        """Return a drawtext filter; the text goes through a file so no character needs escaping."""
        path = f"assets/slides/{name}.txt"
        (self.out / path).write_text(text)
        font = f"fontfile={quote_filter_path(self.font)}:" if self.font else ""
        return (
            f"drawtext={font}textfile={quote_filter_path(path)}:expansion=none:fontsize={size}:"
            f"fontcolor={format_ffmpeg_colour(colour_hex)}:x={x}:y={y}:line_spacing={size // 4}"
        )

    def draw_box(self, x: int, y: int, w: int, h: int, colour_hex: str) -> str:
        """Return a filled drawbox filter."""
        return f"drawbox=x={x}:y={y}:w={w}:h={h}:color={format_ffmpeg_colour(colour_hex)}:t=fill"

    def build_filters(self, number: int, slide: Slide, end_text: str) -> list[str]:
        """Return the filter chain for one slide, laid out on the brand's spacing."""
        tag = f"{number:02d}"
        pal, margin = self.palette, self.margin
        title_px, body_px = int(self.type["title_px"]), int(self.type["body_px"])
        caption_px = int(self.type["caption_px"])
        width = WIDTH - 2 * margin
        caption_y = HEIGHT - margin - caption_px
        if slide.kind == "title":
            title = wrap(slide.title, title_px, width, self.measure)
            lines = title.count("\n") + 1
            y = (HEIGHT - lines * title_px * 5 // 4) // 2
            return [
                self.draw_box(margin, y - 48, 160, 8, pal["accent"]),
                self.draw_text(f"{tag}-title", title, title_px, pal["text"], margin, y),
                self.draw_text(
                    f"{tag}-sub",
                    slide.bullets[0],
                    body_px,
                    pal["muted"],
                    margin,
                    y + lines * title_px * 5 // 4 + 24,
                ),
            ]
        if slide.kind == "end":
            text = wrap(end_text, title_px, width, self.measure)
            return [
                self.draw_box(margin, HEIGHT // 2 - 80, 160, 8, pal["accent"]),
                self.draw_text(f"{tag}-end", text, title_px, pal["text"], margin, HEIGHT // 2 - 32),
            ]
        indent = margin + 64
        wrapped = [wrap(b, body_px, width - 128, self.measure) for b in slide.bullets]
        line_h = body_px * 5 // 4
        gap = body_px
        panel_y = margin + title_px * 2
        panel_h = sum(w.count("\n") + 1 for w in wrapped) * line_h + gap * (len(wrapped) + 1)
        chain = [
            self.draw_text(f"{tag}-head", slide.title, title_px, pal["text"], margin, margin),
            self.draw_box(margin, panel_y, width, panel_h, pal["surface"]),
        ]
        y = panel_y + gap
        for index, block in enumerate(wrapped):
            chain.append(self.draw_box(margin + 24, y + body_px // 3, 16, 16, pal["accent"]))
            chain.append(self.draw_text(f"{tag}-b{index}", block, body_px, pal["text"], indent, y))
            y += (block.count("\n") + 1) * line_h + gap
        chain.append(
            self.draw_text(
                f"{tag}-cap", "Illustrative example", caption_px, pal["muted"], margin, caption_y
            )
        )
        return chain

    def render(self, number: int, slide: Slide, end_text: str) -> Path:
        """Write assets/slides/NN.png and return its path relative to the package directory."""
        relative = Path("assets/slides") / f"{number:02d}.png"
        background = self.title_bg if slide.kind != "content" else self.palette["background"]
        chain = ",".join(self.build_filters(number, slide, end_text))
        run(
            ["ffmpeg", "-y", "-v", "error", "-f", "lavfi"]
            + ["-i", f"color=c={format_ffmpeg_colour(background)}:s={WIDTH}x{HEIGHT}:d=1"]
            + ["-vf", chain, "-frames:v", "1", str(relative)],
            cwd=self.out,
        )
        return relative


# ---- narration -------------------------------------------------------------------------------------


@dataclass
class Voice:
    """A way to turn one line of text into a WAV file."""

    source: str  # "user" or "default-tts"
    name: str
    command: list[str]  # placeholders {text} and {out}; empty for flite, which is a filter
    reason: str
    text_via: str = "argument"  # how the line reaches the tool: "argument", "stdin" or "filter"


def find_piper_model() -> Path | None:
    """Return the piper voice model from $PIPER_MODEL or ~/.local/share/piper, if any."""
    configured = os.environ.get("PIPER_MODEL")
    if configured and Path(configured).is_file():
        return Path(configured)
    models = sorted((Path.home() / ".local" / "share" / "piper").glob("*.onnx"))
    return models[0] if models else None


def pick_voice(brand: dict[str, dict[str, Any]]) -> Voice | None:
    """Voice order: the brand's tts_command, else the best default voice on this machine, else None."""
    custom = str(brand["voice"]["tts_command"]).strip()
    if custom:
        command = shlex.split(custom)
        return Voice("user", command[0], command, "")
    no_voice = (
        "no voice.tts_command in the brand file, so the best default voice found here was used"
    )
    # Best first: macOS voices are good and need no setup; piper is neural; espeak-ng and flite are
    # robotic but near-universal.
    if shutil.which("say"):
        return Voice(
            "default-tts",
            "macOS say:Samantha",
            ["say", "-v", "Samantha", "-o", "{out}", "{text}"],
            no_voice,
        )
    model = find_piper_model()
    if shutil.which("piper") and model:
        return Voice(
            "default-tts",
            f"piper:{model.stem}",
            ["piper", "-m", str(model), "-f", "{out}"],
            no_voice,
            "stdin",
        )
    if shutil.which("espeak-ng"):
        return Voice(
            "default-tts", "espeak-ng:en", ["espeak-ng", "-w", "{out}", "{text}"], no_voice
        )
    if "flite" in run(["ffmpeg", "-hide_banner", "-filters"]).stdout.split():
        return Voice("default-tts", "flite:slt", [], no_voice, "filter")
    return None


def speak(voice: Voice, text: str, out: Path) -> None:
    """Write `text` spoken by `voice` to `out` (WAV, any rate)."""
    if voice.text_via == "filter":
        with tempfile.TemporaryDirectory() as scratch:
            source = Path(scratch) / "line.txt"
            source.write_text(text)
            run(
                [
                    "ffmpeg",
                    "-y",
                    "-v",
                    "error",
                    "-f",
                    "lavfi",
                    "-i",
                    f"flite=textfile={quote_filter_path(str(source))}:voice=slt",
                    str(out),
                ]
            )
        return
    command = [a.replace("{out}", str(out)).replace("{text}", text) for a in voice.command]
    # piper reads the text from standard input; the other tools take it as an argument.
    run(command, input_text=text if voice.text_via == "stdin" else None)
    if not out.is_file() or out.stat().st_size == 0:
        raise DemoError(f"voice {voice.name} wrote no audio to {out}")


def normalise_loudness(source: Path, target: Path) -> None:
    """Write `source` to `target` at -16 LUFS, the same way media_normalise.py does for any other file."""
    try:
        media_normalise.normalise_file(source, target)
    except (media_check.InputError, media_check.ToolError, media_normalise.BarsNotReached) as error:
        raise DemoError(f"cannot set the level of {source.name}: {error}") from error


# ---- build -----------------------------------------------------------------------------------------


def composite(
    out: Path,
    images: list[Path],
    audio: list[Path | None],
    seconds: list[float],
    level_filter: str,
) -> list[str]:
    """Build the final video and return the exact ffmpeg command used, runnable from `out`.

    `level_filter` sets the narration's level (media_normalise.build_filter), applied before the encoder.
    """
    command = ["ffmpeg", "-y", "-v", "error"]
    for image, length in zip(images, seconds, strict=True):
        command += ["-loop", "1", "-framerate", str(FPS), "-t", f"{length:.3f}", "-i", str(image)]
    parts = [f"[{i}:v]scale={WIDTH}:{HEIGHT},setsar=1[v{i}]" for i in range(len(images))]
    parts.append(
        "".join(f"[v{i}]" for i in range(len(images))) + f"concat=n={len(images)}:v=1:a=0[v]"
    )
    maps = ["-map", "[v]"]
    codec = ["-c:v", "libx264", "-preset", "veryfast", "-pix_fmt", "yuv420p", "-r", str(FPS)]
    if all(audio):
        first_audio = len(images)
        for line in audio:
            command += ["-i", str(line)]
        for i, length in enumerate(seconds):
            parts.append(f"[{first_audio + i}:a]{MONO},apad=whole_dur={length:.3f}[a{i}]")
        parts.append(
            "".join(f"[a{i}]" for i in range(len(images)))
            + f"concat=n={len(images)}:v=0:a=1,{level_filter},aresample={SAMPLE_RATE},{MONO}[a]"
        )
        maps += ["-map", "[a]"]
        codec += ["-c:a", "aac", "-b:a", "160k"]
    command += ["-filter_complex", ";".join(parts)] + maps + codec
    command += ["-movflags", "+faststart", f"{NAME}.mp4"]
    try:
        run(command, cwd=out)
    except BaseException:
        # ffmpeg may have written a few bytes before it failed, timed out or was stopped by a signal
        # (exit_on_signal makes the stop an exception); that is not a video.
        (out / f"{NAME}.mp4").unlink(missing_ok=True)
        raise
    return command


def build_video(
    out: Path, images: list[Path], audio: list[Path | None], seconds: list[float]
) -> list[str]:
    """Build the video, set its audio to the bars by measuring the written file, return the last command.

    The bars are measured on the encoded file, so the level filter is chosen by media_normalise.reach_bars
    around the composite, not fixed beforehand. A video that cannot reach them is deleted.
    """
    video = out / f"{NAME}.mp4"
    if not all(audio):
        return composite(out, images, audio, seconds, "")
    commands: list[list[str]] = []

    def render(levels: media_normalise.Levels) -> media_normalise.Measured:
        commands.append(
            composite(out, images, audio, seconds, media_normalise.build_filter(levels))
        )
        try:
            return media_check.measure_loudness(video)
        except media_check.ToolError as error:
            raise DemoError(f"cannot measure {video.name}: {error}") from error

    try:
        try:
            media_normalise.reach_bars(
                render, media_normalise.Levels(0.0, media_normalise.START_CEILING)
            )
        except media_normalise.BarsNotReached as error:
            raise DemoError(str(error)) from error
    except BaseException:
        # A video whose level is unmeasured or out of the bars is not a result, nor is one cut short
        # by a signal.
        video.unlink(missing_ok=True)
        raise
    return commands[-1]


def build(out: Path, brand_path: Path, font_arg: Path | None) -> int:
    """Build the package in `out`, run media_check on it and return its exit code."""
    require_ffmpeg()
    brand, missing = brand_check.load_brand(brand_path)
    failing = brand_check.find_failing_pairs(brand)
    if failing:
        for foreground, background, ratio in failing:
            print(
                f"make_demo: brand colour pair {foreground} on {background} is {ratio:.1f}:1, "
                f"below WCAG AA {brand_check.AA_RATIO}:1",
                file=sys.stderr,
            )
        raise DemoError(
            "fix the colours above (run brand_check.py for the report); nothing was built"
        )
    too_long = {
        key: seconds
        for key, seconds in brand["frames"].items()
        if key in ("title_seconds", "end_seconds") and seconds > media_check.DEFAULT_MAX_FREEZE
    }
    if too_long:
        # The frame is a still picture, which media_check's freeze check fails past this length.
        raise DemoError(
            f"{', '.join(f'frames.{k} = {v}' for k, v in too_long.items())} is above "
            f"{media_check.DEFAULT_MAX_FREEZE:g} s, the longest still picture media_check accepts; "
            "nothing was built"
        )
    try:
        for sub in ("slides", "audio"):
            (out / "assets" / sub).mkdir(parents=True, exist_ok=True)
    except OSError as error:
        raise DemoError(f"cannot create the output directory {out}: {error}") from error
    font = find_font(str(brand["type"]["family"]), font_arg)
    probe = ["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=s=64x64:d=1"]
    option = f"fontfile={quote_filter_path(font)}:" if font else ""
    tried = run(
        probe + ["-vf", f"drawtext={option}text=x", "-frames:v", "1", "-f", "null", "-"],
        check=False,
    )
    if tried.returncode != 0:
        raise DemoError(
            "drawtext cannot find a font; pass --font /path/to/font.ttf "
            f"(any TrueType font works)\n{tried.stderr[-500:]}"
        )
    if font is None:
        # The probe passed, so ffmpeg did find a font; saying "none found" first would be untrue.
        print(f"make_demo: {describe_default_font(str(brand['type']['family']))}", file=sys.stderr)
    end_text = brand["frames"]["end_text"] or brand["brand"]["name"] or SLIDES[0].title
    renderer = Renderer(brand, font, out)
    images = [renderer.render(n, s, end_text) for n, s in enumerate(SLIDES, 1)]

    voice = pick_voice(brand)
    audio: list[Path | None] = []
    seconds: list[float] = []
    minimum = {
        "title": float(brand["frames"]["title_seconds"]),
        "end": float(brand["frames"]["end_seconds"]),
    }
    with tempfile.TemporaryDirectory() as scratch:
        for n, slide in enumerate(SLIDES, 1):
            floor = minimum.get(slide.kind, CONTENT_MIN_SECONDS)
            if voice is None:
                audio.append(None)
                seconds.append(
                    max(floor, SILENT_CONTENT_SECONDS) if slide.kind == "content" else floor
                )
                continue
            raw = Path(scratch) / f"{n:02d}.wav"
            speak(voice, slide.voiceover, raw)
            target = Path("assets/audio") / f"{n:02d}.wav"
            normalise_loudness(raw, out / target)
            audio.append(target)
            seconds.append(
                max(floor, media_check.get_duration(media_check.probe(out / target)) + TAIL_SECONDS)
            )

    command = build_video(out, images, audio, seconds)
    if voice is None:
        voice_record = {
            "source": "none",
            "name": "",
            "reason": "no voice.tts_command is configured and no text-to-speech tool was found "
            "(tried say, piper with a model, espeak-ng, ffmpeg flite)",
        }
    else:
        voice_record = {"source": voice.source, "name": voice.name, "reason": voice.reason}
    sections, start = [], 0.0
    for slide, image, line, length in zip(SLIDES, images, audio, seconds, strict=True):
        sections.append(
            {
                "title": slide.title or "End",
                "slide": str(image),
                "voiceover": str(line) if line else None,
                "music": None,
                "start": round(start, 3),
                "duration": round(length, 3),
            }
        )
        start += length
    brand_file = None if brand_path == brand_check.TEMPLATE else str(brand_path)
    manifest = {
        "audience": AUDIENCE,
        "subject": SUBJECT,
        "voice": voice_record,
        "brand": {"file": brand_file, "missing": missing},
        "command": shlex.join(command),
        "sections": sections,
    }
    (out / "assets" / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")

    done = run(
        [sys.executable, str(CHECKS / "media_check.py"), f"{NAME}.mp4"]
        + ["--brand", str(brand_path.resolve())],
        check=False,
        cwd=out,
    )
    (out / "CHECK.txt").write_text(done.stdout + done.stderr)
    print(done.stdout + done.stderr, end="")
    return done.returncode


def exit_on_signal(signum: int, _frame: Any) -> None:
    """Turn SIGTERM or SIGHUP into SystemExit, so `finally` and `except` clean up and ffmpeg is killed."""
    raise SystemExit(128 + signum)


def main() -> int:
    """Parse arguments and build."""
    # Without this, SIGTERM and SIGHUP end Python at once and leave a partial video and a running ffmpeg.
    # The same small handler as ux_render.py's.
    for signum in (signal.SIGTERM, signal.SIGHUP):
        signal.signal(signum, exit_on_signal)
    parser = argparse.ArgumentParser(description=(__doc__ or "").split("\n\n")[0])
    parser.add_argument(
        "out", nargs="?", type=Path, default=Path(__file__).resolve().parent / "out"
    )
    parser.add_argument(
        "--brand", type=Path, help="default: .review-loop/brand.toml, else the template"
    )
    parser.add_argument(
        "--font", type=Path, help="font file for drawtext (default: found automatically)"
    )
    args = parser.parse_args()
    try:
        return build(
            args.out.resolve(), brand_check.find_brand_file(args.brand).resolve(), args.font
        )
    except brand_check.BrandError as error:
        print(f"make_demo: {error}", file=sys.stderr)
        return 2
    except (DemoError, media_check.ToolError) as error:
        print(f"make_demo: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
