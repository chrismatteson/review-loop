"""brand_check.py and the brand template, run as real processes; make_demo.py's handling of a brand file.

make_demo.py needs ffmpeg for its own tests: they fail, not skip, without it (see test_media_check.py).
"""

import importlib
import os
import shutil
import signal
import subprocess
import sys
import time
import tomllib
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).parents[1]
SKILL = ROOT / "skills" / "review-loop"
CHECKS = SKILL / "scripts" / "checks"
TEMPLATE = SKILL / "references" / "brand" / "brand.toml"
MAKE_DEMO = ROOT / "docs" / "examples" / "demo-video" / "make_demo.py"
sys.path.insert(0, str(CHECKS))
import brand_check  # noqa: E402 -- imported to test the colour maths directly
import demo_runs  # noqa: E402 -- a sibling test helper, imported by bare name

# ---- brand_check ---------------------------------------------------------------------------------


def run_brand_check(args: list[str | Path], cwd: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(CHECKS / "brand_check.py"), *map(str, args)],
        capture_output=True,
        text=True,
        cwd=cwd,
        check=False,
    )


def list_template_fields() -> list[str]:
    data = tomllib.loads(TEMPLATE.read_text())
    return [f"{table}.{key}" for table, fields in data.items() for key in fields]


def test_template_reports_every_field_missing(tmp_path: Path) -> None:
    done = run_brand_check([TEMPLATE], tmp_path)
    assert done.returncode == 0
    reported = [
        line.split()[1].rstrip(":")
        for line in done.stdout.splitlines()
        if line.startswith("missing ")
    ]
    assert reported == list_template_fields()
    assert "logo: none configured -- no logo will be shown; never draw one" in done.stdout


def test_every_template_field_is_commented_fill_in() -> None:
    comment: list[str] = []
    for line in TEMPLATE.read_text().splitlines():
        if line.startswith("#"):
            comment.append(line)
        elif "=" in line:
            assert any(c.startswith("# FILL IN:") for c in comment), (
                f"{line} has no FILL IN comment"
            )
            comment = []
        else:
            comment = []


def test_filled_fields_are_not_reported(tmp_path: Path) -> None:
    mine = tmp_path / "brand.toml"
    mine.write_text(
        '[brand]\nname = "Acme Analytics"\n[palette]\naccent = "#4DA3FF"\n[voice]\naudience = "analysts"\n'
    )
    done = run_brand_check([mine], tmp_path)
    assert done.returncode == 0
    assert "brand.name" not in done.stdout
    assert "palette.accent" not in done.stdout
    assert "voice.audience" not in done.stdout
    assert "missing palette.background" in done.stdout
    assert "missing logo.dark" in done.stdout


def test_failing_pair_exits_1(tmp_path: Path) -> None:
    mine = tmp_path / "brand.toml"
    mine.write_text('[palette]\ntext = "#303438"\n')  # dark text on the default dark background
    done = run_brand_check([mine], tmp_path)
    assert done.returncode == 1
    assert "FAIL contrast text" in done.stdout


def test_malformed_file_exits_2(tmp_path: Path) -> None:
    for text in ("[palette\n", '[palette]\naccnt = "#FFFFFF"\n', '[palette]\naccent = "teal"\n'):
        mine = tmp_path / "brand.toml"
        mine.write_text(text)
        assert run_brand_check([mine], tmp_path).returncode == 2, text


def test_empty_palette_colour_uses_the_default(tmp_path: Path) -> None:
    mine = tmp_path / "brand.toml"
    mine.write_text('[palette]\nbackground = ""\n')
    done = run_brand_check([mine], tmp_path)
    assert done.returncode == 0, done.stderr
    assert "Traceback" not in done.stderr
    assert "missing palette.background" in done.stdout


def test_empty_fields_report_what_they_fall_back_to(tmp_path: Path) -> None:
    done = run_brand_check([TEMPLATE], tmp_path)
    assert "frames.background: not filled in; using palette.background" in done.stdout
    assert "voice.tts_command: not filled in; using the best default voice" in done.stdout
    assert "using ''" in done.stdout  # fields with no fallback, such as brand.name
    assert (
        "frames.end_text: not filled in; using the brand name, else the demo title" in done.stdout
    )


def test_missing_logo_path_is_reported(tmp_path: Path) -> None:
    mine = tmp_path / "brand.toml"
    mine.write_text('[logo]\ndark = "nope.svg"\n')
    done = run_brand_check([mine], tmp_path)
    assert done.returncode == 0
    assert "warning logo.dark: nope.svg does not exist" in done.stdout


FILLED_BRAND = """
[brand]
name = "Acme"
[logo]
dark = "dark.svg"
light = "light.svg"
clear_space = "one logo height"
[palette]
background = "#FFFFFF"
surface = "#F0F0F0"
text = "#111111"
muted = "#555555"
accent = "#0044AA"
text_on_accent = "#FFFFFF"
[type]
family = "Acme Sans"
title_px = 64
body_px = 36
caption_px = 24
[voice]
tone = "warm"
audience = "analysts"
tts_command = "my-tts {text} {out}"
[spacing]
base_px = 4
scale = [4, 8, 12]
safe_margin_px = 64
max_measure_chars = 60
[frames]
title_seconds = 4
end_seconds = 4
background = "#EEEEEE"
end_text = "acme.example"
"""


def test_fully_filled_file_reports_no_missing_fields(tmp_path: Path) -> None:
    mine = tmp_path / "brand.toml"
    mine.write_text(FILLED_BRAND)
    (tmp_path / "dark.svg").write_text("<svg/>")
    (tmp_path / "light.svg").write_text("<svg/>")
    filled = tomllib.loads(FILLED_BRAND)
    assert [f"{t}.{k}" for t, fields in filled.items() for k in fields] == list_template_fields()
    done = run_brand_check([mine], tmp_path)
    assert done.returncode == 0, done.stdout + done.stderr
    assert "missing " not in done.stdout
    assert "warning" not in done.stdout


def test_missing_brand_file_says_does_not_exist(tmp_path: Path) -> None:
    done = run_brand_check([tmp_path / "nope.toml"], tmp_path)
    assert done.returncode == 2
    assert "does not exist" in done.stderr
    assert "cannot read as TOML" not in done.stderr


def test_wrong_type_message_uses_the_right_article(tmp_path: Path) -> None:
    mine = tmp_path / "brand.toml"
    mine.write_text('[type]\ntitle_px = "big"\n')
    assert "must be an int" in run_brand_check([mine], tmp_path).stderr
    mine.write_text("[brand]\nname = 5\n")
    assert "must be a str" in run_brand_check([mine], tmp_path).stderr


def test_template_default_pairs_meet_aa() -> None:
    brand, _ = brand_check.load_brand(TEMPLATE)
    assert ("palette.text", "frames.background") in brand_check.TEXT_PAIRS
    for foreground, background in brand_check.TEXT_PAIRS:
        contrast = brand_check.compute_contrast(
            brand_check.find_colour(brand, foreground), brand_check.find_colour(brand, background)
        )
        assert contrast >= 4.5, (foreground, background)


def test_light_background_fails_brand_check_naming_the_field(tmp_path: Path) -> None:
    mine = tmp_path / "brand.toml"
    mine.write_text('[frames]\nbackground = "#9AA0A6"\n')
    done = run_brand_check([mine], tmp_path)
    assert done.returncode == 1
    assert "FAIL contrast text #F2F4F5 on frames.background #9AA0A6" in done.stdout


def test_make_demo_refuses_a_failing_background_before_rendering(tmp_path: Path) -> None:
    mine = tmp_path / "brand.toml"
    mine.write_text('[frames]\nbackground = "#9AA0A6"\n[palette]\nmuted = "#F0F0F0"\n')
    out = tmp_path / "demo"
    done = subprocess.run(
        [sys.executable, str(MAKE_DEMO), str(out), "--brand", str(mine)],
        capture_output=True,
        text=True,
        cwd=tmp_path,
        timeout=300,
        check=False,
    )
    assert done.returncode != 0
    assert "palette.text on frames.background" in done.stderr
    assert "palette.muted on frames.background" in done.stderr  # every failing pair, not the first
    assert not out.exists()


def test_contrast_matches_wcag_reference_values() -> None:
    assert brand_check.compute_contrast("#000000", "#FFFFFF") == pytest.approx(21.0)
    assert brand_check.compute_contrast("#777777", "#FFFFFF") == pytest.approx(4.48, abs=0.01)


# ---- brand values and error handling ---------------------------------------------------------------

BAD_VALUES = [
    ("type", "title_px = 0", "type.title_px"),
    ("type", "body_px = -1", "type.body_px"),
    ("type", "caption_px = 0", "type.caption_px"),
    ("spacing", "base_px = 0", "spacing.base_px"),
    ("spacing", "max_measure_chars = 0", "spacing.max_measure_chars"),
    ("frames", "title_seconds = -3", "frames.title_seconds"),
    ("frames", "end_seconds = 0", "frames.end_seconds"),
    ("spacing", "safe_margin_px = -1", "spacing.safe_margin_px"),
    ("spacing", "scale = []", "spacing.scale"),
    ("spacing", 'scale = ["a", {x = 1}]', "spacing.scale"),
    ("spacing", "scale = [8, 0]", "spacing.scale"),
    ("spacing", "scale = [8, true]", "spacing.scale"),
    ("voice", "tts_command = 'say \"hello'", "voice.tts_command"),
    ("voice", 'tts_command = "my-tts"', "voice.tts_command"),
    ("voice", 'tts_command = "my-tts {text}"', "voice.tts_command"),
]


def write_bad_brand(tmp_path: Path, table: str, line: str) -> Path:
    mine = tmp_path / "brand.toml"
    mine.write_text(f"[{table}]\n{line}\n")
    return mine


@pytest.mark.parametrize(("table", "line", "field"), BAD_VALUES)
def test_unusable_value_exits_2_naming_the_field(
    tmp_path: Path, table: str, line: str, field: str
) -> None:
    mine = write_bad_brand(tmp_path, table, line)
    done = run_brand_check([mine], tmp_path)
    assert done.returncode == 2, done.stdout + done.stderr
    assert "Traceback" not in done.stderr
    assert len(done.stderr.strip().splitlines()) == 1, done.stderr
    assert field in done.stderr
    assert "PASS" not in done.stdout


@pytest.mark.parametrize(("table", "line", "field"), BAD_VALUES)
def test_media_check_exits_2_on_the_same_unusable_value(
    tmp_path: Path, table: str, line: str, field: str
) -> None:
    mine = write_bad_brand(tmp_path, table, line)
    video = tmp_path / "video.mp4"
    video.write_bytes(b"not a video")
    done = subprocess.run(
        [sys.executable, str(CHECKS / "media_check.py"), str(video), "--brand", str(mine)],
        capture_output=True,
        text=True,
        cwd=tmp_path,
        timeout=60,
        check=False,
    )
    assert done.returncode == 2, done.stdout + done.stderr
    assert "Traceback" not in done.stderr
    assert field in done.stderr


def test_usable_edge_values_pass(tmp_path: Path) -> None:
    mine = tmp_path / "brand.toml"
    mine.write_text(
        "[spacing]\nsafe_margin_px = 0\nscale = [1]\n[voice]\ntts_command = \"my-tts 'a b' {text} {out}\"\n"
    )
    done = run_brand_check([mine], tmp_path)
    assert done.returncode == 0, done.stdout + done.stderr


def run_make_demo(
    tmp_path: Path, *args: str | Path, env: dict[str, str] | None = None
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(MAKE_DEMO), *map(str, args)],
        capture_output=True,
        text=True,
        cwd=tmp_path,
        env=env,
        timeout=60,
        check=False,
    )


def test_make_demo_refuses_an_unusable_brand_value_within_seconds(tmp_path: Path) -> None:
    # end_seconds = 0 used to make ffmpeg's concat wait until the 600 s tool timeout.
    mine = write_bad_brand(tmp_path, "frames", "end_seconds = 0")
    out = tmp_path / "demo"
    done = run_make_demo(tmp_path, out, "--brand", mine)
    assert done.returncode == 2, done.stdout + done.stderr
    assert "frames.end_seconds" in done.stderr
    assert "Traceback" not in done.stderr
    assert not out.exists()


def test_make_demo_refuses_a_frame_longer_than_the_freeze_limit(tmp_path: Path) -> None:
    mine = write_bad_brand(tmp_path, "frames", "title_seconds = 21")
    out = tmp_path / "demo"
    done = run_make_demo(tmp_path, out, "--brand", mine)
    assert done.returncode != 0
    assert "frames.title_seconds" in done.stderr and "Traceback" not in done.stderr
    assert not out.exists()


@pytest.mark.parametrize("names_no_font", [False, True], ids=["host-fonts", "no-font-file-named"])
def test_make_demo_with_a_voice_that_is_not_installed_stops_with_one_line(
    tmp_path: Path, names_no_font: bool
) -> None:
    mine = write_bad_brand(tmp_path, "voice", 'tts_command = "no-such-tts {text} {out}"')
    args: list[str | Path] = [tmp_path / "demo", "--brand", mine]
    if names_no_font:
        done = demo_runs.run_make_demo_naming_no_font(tmp_path, *args, timeout=60)
    else:
        done = run_make_demo(tmp_path, *args)
    assert done.returncode != 0
    assert "Traceback" not in done.stderr
    errors = demo_runs.list_error_lines(done.stderr)
    assert len(errors) == 1, done.stderr
    assert "no-such-tts" in errors[0]
    if names_no_font:
        assert done.stderr.splitlines() == [demo_runs.NO_FC_MATCH_NOTE, errors[0]]


def test_make_demo_into_a_file_stops_with_one_line(tmp_path: Path) -> None:
    target = tmp_path / "taken"
    target.write_text("a file")
    done = run_make_demo(tmp_path, target)
    assert done.returncode != 0
    assert "Traceback" not in done.stderr
    assert len(done.stderr.strip().splitlines()) == 1, done.stderr
    assert str(target) in done.stderr


def test_failed_composite_leaves_no_video(tmp_path: Path) -> None:
    real = shutil.which("ffmpeg")
    assert real, "ffmpeg must be on PATH"
    fake_bin = tmp_path / "fake-bin"
    fake_bin.mkdir()
    (fake_bin / "ffmpeg").symlink_to(Path(__file__).parent / "fakes" / "ffmpeg.py")
    out = tmp_path / "demo"
    out.mkdir()
    # A video from an earlier build, or a stub from a run that died halfway, is not a result either.
    (out / "schema-check-demo.mp4").write_bytes(b"x" * 48)
    env = {
        **os.environ,
        "PATH": f"{fake_bin}{os.pathsep}{os.environ['PATH']}",
        "FAKE_FFMPEG_REAL": real,
        "FAKE_FFMPEG_FAIL_ON": "concat",
    }
    done = run_make_demo(tmp_path, out, env=env)
    assert done.returncode != 0
    assert "Traceback" not in done.stderr
    assert not (out / "schema-check-demo.mp4").exists()


def test_a_signal_during_the_composite_kills_ffmpeg_and_leaves_no_video(tmp_path: Path) -> None:
    real = shutil.which("ffmpeg")
    assert real, "ffmpeg must be on PATH"
    fake_bin = tmp_path / "fake-bin"
    fake_bin.mkdir()
    (fake_bin / "ffmpeg").symlink_to(Path(__file__).parent / "fakes" / "ffmpeg.py")
    out = tmp_path / "demo"
    out.mkdir()
    (out / "schema-check-demo.mp4").write_bytes(b"x" * 48)
    pid_file = tmp_path / "ffmpeg.pid"
    env = {
        **os.environ,
        "PATH": f"{fake_bin}{os.pathsep}{os.environ['PATH']}",
        "FAKE_FFMPEG_REAL": real,
        "FAKE_FFMPEG_HANG_ON": "concat",
        "FAKE_FFMPEG_PID_FILE": str(pid_file),
    }
    build = subprocess.Popen(
        [sys.executable, str(MAKE_DEMO), str(out)],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        env=env,
        cwd=tmp_path,
    )
    try:
        deadline = time.monotonic() + 120
        while not pid_file.exists() and time.monotonic() < deadline:
            time.sleep(0.05)
        assert pid_file.exists(), "make_demo never reached the composite"
        ffmpeg_pid = int(pid_file.read_text())
        build.send_signal(signal.SIGTERM)
        assert build.wait(timeout=30) == 128 + signal.SIGTERM
    finally:
        if build.poll() is None:
            build.kill()
            build.wait()
        build.communicate()
    deadline = time.monotonic() + 5
    while Path(f"/proc/{ffmpeg_pid}").exists() and time.monotonic() < deadline:
        time.sleep(0.05)
    assert not Path(f"/proc/{ffmpeg_pid}").exists(), "ffmpeg is still running"
    assert not (out / "schema-check-demo.mp4").exists()


def load_make_demo() -> Any:
    sys.path.insert(0, str(MAKE_DEMO.parent))
    try:
        return importlib.import_module("make_demo")
    finally:
        sys.path.remove(str(MAKE_DEMO.parent))


def test_a_tool_that_outlives_the_timeout_stops_the_build_with_one_line(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    make_demo = load_make_demo()
    monkeypatch.setattr(make_demo.media_check, "TOOL_SECONDS", 0.2)
    with pytest.raises(make_demo.DemoError) as stopped:
        make_demo.run(["sleep", "5"])
    message = str(stopped.value)
    assert "sleep" in message and "\n" not in message


def test_a_tool_that_reads_standard_input_gets_none() -> None:
    make_demo = load_make_demo()
    done = make_demo.run(["cat"], check=False)
    assert done.returncode == 0 and done.stdout == ""


# ---- one loader contract ---------------------------------------------------------------------------

UX_SCRIPTS = ["ux_audience", "ux_walkthrough", "ux_reading_level", "ux_cli", "ux_render"]
# (script, how the file is named on the command line, the documented exit code)
LOADERS = [
    ("brand_check", [], 2),
    ("media_check", ["--brand"], 2),
    ("media_check", ["--manifest"], 2),
    *[(name, ["--product"], 1) for name in UX_SCRIPTS],
]
FILE_KINDS = ["missing", "directory", "unreadable", "not-utf8", "syntax-error"]


def make_unusable_file(tmp_path: Path, kind: str) -> Path:
    path = tmp_path / f"{kind}.cfg"
    if kind == "directory":
        path.mkdir()
    elif kind == "unreadable" and os.geteuid() == 0:
        # root reads a chmod 000 file, so use a case root cannot read either: a symlink to itself.
        path.symlink_to(path.name)
    elif kind == "unreadable":
        path.write_text("x = 1\n")
        path.chmod(0)
    elif kind == "not-utf8":
        path.write_bytes(b"\xff\xfe = \x00 bad")
    elif kind == "syntax-error":
        path.write_text("x = (\n")
    return path


@pytest.mark.parametrize("kind", FILE_KINDS)
@pytest.mark.parametrize(
    ("script", "option", "expected"), LOADERS, ids=[f"{s}{''.join(o)}" for s, o, _ in LOADERS]
)
def test_an_unusable_config_file_is_named_and_never_a_traceback(
    tmp_path: Path, script: str, option: list[str], expected: int, kind: str
) -> None:
    path = make_unusable_file(tmp_path, kind)
    video = tmp_path / "video.mp4"
    video.write_bytes(b"not a video")
    command = [sys.executable, str(CHECKS / f"{script}.py")]
    if script == "media_check":
        command.append(str(video))
    command += [*option, str(path)] if option else [str(path)]
    done = subprocess.run(
        command, capture_output=True, text=True, cwd=tmp_path, timeout=60, check=False
    )
    assert done.returncode == expected, done.stdout + done.stderr
    assert "Traceback" not in done.stderr
    assert path.name in done.stdout + done.stderr
    assert "PASS" not in done.stdout


def test_a_video_whose_audio_never_reaches_the_bars_is_deleted(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    make_demo = load_make_demo()
    video = tmp_path / f"{make_demo.NAME}.mp4"

    def write_video(*_args: object) -> list[str]:
        video.write_bytes(b"x" * 100)  # what the composite would have written
        return ["ffmpeg"]

    monkeypatch.setattr(make_demo, "composite", write_video)
    monkeypatch.setattr(make_demo.media_check, "measure_loudness", lambda _video: (-30.0, -20.0))
    with pytest.raises(make_demo.DemoError, match="not inside the bars"):
        make_demo.build_video(tmp_path, [tmp_path / "a.png"], [tmp_path / "a.wav"], [1.0])
    assert not video.exists()
