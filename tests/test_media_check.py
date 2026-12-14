"""media_check.py and make_demo.py, run as real processes (brand_check.py is in test_brand_check.py).

One good sample video is built per session with ffmpeg; each failing variant is derived from it, so the
whole module costs a handful of one-second encodes.
"""

import json
import os
import shlex
import shutil
import subprocess
import sys
import tomllib
from pathlib import Path

import pytest

ROOT = Path(__file__).parents[1]
SKILL = ROOT / "skills" / "review-loop"
CHECKS = SKILL / "scripts" / "checks"
MAKE_DEMO = ROOT / "docs" / "examples" / "demo-video" / "make_demo.py"
sys.path.insert(0, str(CHECKS))
import demo_runs  # noqa: E402 -- a sibling test helper, imported by bare name
import media_check  # noqa: E402 -- reused to measure the test audio, as the real check does


def require_ffmpeg() -> None:
    """Fail loudly when ffmpeg is missing: these tests are the evidence the media checks work."""
    if not (shutil.which("ffmpeg") and shutil.which("ffprobe")):
        pytest.fail("ffmpeg and ffprobe must be on PATH to run the media checks (see checks.sh)")


ALL_IDS = list(media_check.CHECK_IDS)
BACKGROUND = "0x1E2124"  # the template's palette.background
OTHER = "0x2A2E33"
TEXT = "0xF2F4F5"  # the template's palette.text


def run_ffmpeg(*args: str | Path) -> None:
    subprocess.run(
        ["ffmpeg", "-y", "-v", "error", *map(str, args)],
        check=True,
        capture_output=True,
        timeout=120,
    )


def find_pids_by_cmdline(text: str) -> list[int]:
    """Return the pids of live processes whose command line contains `text` (Linux /proc)."""
    found = []
    for entry in Path("/proc").iterdir():
        if not entry.name.isdigit() or int(entry.name) == os.getpid():
            continue
        try:
            command = (entry / "cmdline").read_bytes().replace(b"\0", b" ").decode(errors="replace")
        except OSError:  # the process ended while we looked
            continue
        if text in command:
            found.append(int(entry.name))
    return found


def make_tone(path: Path, lufs: float, seconds: int = 6) -> Path:
    """A 440 Hz sine at `lufs` integrated loudness; a sine scales linearly, so one measurement is enough."""
    raw = path.with_suffix(".raw.wav")
    run_ffmpeg("-f", "lavfi", "-i", f"sine=f=440:d={seconds}:r=48000", "-ac", "1", raw)
    measured = media_check.measure_loudness(raw)
    assert measured is not None
    run_ffmpeg("-i", raw, "-af", f"volume={lufs - measured[0]:.3f}dB", path)
    return path


def make_video(
    path: Path,
    audio: Path | None,
    title: str = BACKGROUND,
    middle: str = OTHER,
    faststart: bool = True,
    content: bool = True,
    word: str | None = None,
    ink: str = TEXT,
    word_px: int = 72,
    middle_mark: bool = False,
    size: tuple[int, int] = (1280, 720),
) -> Path:
    """A video of `size` (default 1280x720) at 2 fps: 2 s title colour, 2 s middle colour, 2 s title colour,
    optional narration.

    The title and end segments carry a box in the `ink` colour (needs no font), as a real title would carry
    text; `content=False` leaves them flat, and `word` draws that word with drawtext instead of the box.
    """
    inputs: list[str | Path] = []
    box = f",drawbox=x=160:y=300:w=640:h=120:color={ink}:t=fill" if content else ""
    if word:
        box = f",drawtext=text={word}:fontsize={word_px}:fontcolor={ink}:x=160:y=300"
    # A small mark on the middle segment, like a cursor or a stray caption on an otherwise black picture.
    mark = ",drawbox=x=600:y=360:w=32:h=32:color=white:t=fill" if middle_mark else ""
    for colour, drawn in ((title, box), (middle, mark), (title, box)):
        inputs += [
            "-f",
            "lavfi",
            "-i",
            f"color=c={colour}:s={size[0]}x{size[1]}:r=2:d=2{drawn}",
        ]
    flags: list[str | Path] = [
        "-filter_complex",
        "[0:v][1:v][2:v]concat=n=3:v=1:a=0[v]",
        "-map",
        "[v]",
    ]
    codecs: list[str | Path] = ["-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p"]
    if audio:
        inputs += ["-i", audio]
        # 320k keeps the file above the 50 KB size bar: a solid-colour picture alone is a few KB.
        codecs += ["-map", "3:a", "-c:a", "aac", "-b:a", "320k"]
    if faststart:
        codecs += ["-movflags", "+faststart"]
    run_ffmpeg(*inputs, *flags, *codecs, path)
    return path


def make_silent_copy(source: Path, path: Path) -> Path:
    """The video of `source` without audio, at constant bitrate so it clears the 50 KB size bar."""
    run_ffmpeg(
        *("-i", source, "-an", "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p"),
        *("-b:v", "400k", "-minrate", "400k", "-maxrate", "400k", "-bufsize", "400k"),
        *("-x264-params", "nal-hrd=cbr:filler=1", "-movflags", "+faststart", path),
    )
    return path


def write_manifest(
    path: Path, voice: dict[str, str], lines: list[Path], slides: list[Path] | None = None
) -> Path:
    sections: list[dict[str, str]] = [
        {"title": f"s{i}", "voiceover": str(line)} for i, line in enumerate(lines)
    ]
    sections += [
        {"title": f"slide{i}", "slide": str(slide)} for i, slide in enumerate(slides or [])
    ]
    path.write_text(json.dumps({"voice": voice, "sections": sections}))
    return path


BLACK_BRAND = """
[palette]
background = "#000000"
surface = "#1A1A1A"
text = "#FFFFFF"
muted = "#A3ABB2"
accent = "#2EC4B6"
text_on_accent = "#000000"
"""


def run_media_check_raw(
    video: Path, *args: str | Path, env_path: str | None = None
) -> subprocess.CompletedProcess[str]:
    env = None if env_path is None else {"PATH": env_path}
    return subprocess.run(
        [sys.executable, str(CHECKS / "media_check.py"), str(video), *map(str, args)],
        capture_output=True,
        text=True,
        cwd=video.parent,
        env=env,
        timeout=300,
        check=False,
    )


def run_media_check(
    video: Path, *args: str | Path, env_path: str | None = None
) -> tuple[int, dict[str, tuple[str, str]]]:
    done = run_media_check_raw(video, *args, env_path=env_path)
    found: dict[str, tuple[str, str]] = {}
    for line in done.stdout.splitlines():
        status, check_id, detail = (line + " ").split(" ", 2)
        found[check_id] = (status, detail.strip())
    return done.returncode, found


@pytest.fixture(scope="module")
def sample(tmp_path_factory: pytest.TempPathFactory) -> dict[str, Path]:
    """The good video, its manifest, and the narration lines it lists."""
    require_ffmpeg()
    base = tmp_path_factory.mktemp("media")
    line_a, line_b = make_tone(base / "a.wav", -16.0), make_tone(base / "b.wav", -16.0)
    voice = {"source": "default-tts", "name": "test sine", "reason": "test"}
    manifest = write_manifest(base / "manifest.json", voice, [line_a, line_b])
    video = make_video(base / "good.mp4", make_tone(base / "narration.wav", -16.0))
    return {"base": base, "video": video, "manifest": manifest, "a": line_a, "b": line_b}


def test_good_sample_passes_every_check(sample: dict[str, Path]) -> None:
    code, found = run_media_check(sample["video"], "--manifest", sample["manifest"])
    assert code == 0, found
    assert list(found) == ALL_IDS
    assert {k: v[0] for k, v in found.items()} == {k: "PASS" for k in ALL_IDS}


def test_json_output_and_help(sample: dict[str, Path]) -> None:
    done = subprocess.run(
        [sys.executable, str(CHECKS / "media_check.py"), str(sample["video"]), "--json"],
        capture_output=True,
        text=True,
        check=False,
    )
    data = json.loads(done.stdout)
    assert data["exit"] == done.returncode
    assert [c["check"] for c in data["checks"]] == ALL_IDS
    helped = subprocess.run(
        [sys.executable, str(CHECKS / "media_check.py"), "--help"], capture_output=True, text=True
    )
    assert helped.returncode == 0 and "usage" in helped.stdout.lower()


def assert_only_fails(found: dict[str, tuple[str, str]], failing: str) -> None:
    assert found[failing][0] == "FAIL", found
    assert [k for k, v in found.items() if v[0] == "FAIL"] == [failing], found


def test_too_quiet_fails_loudness(sample: dict[str, Path]) -> None:
    video = make_video(sample["base"] / "quiet.mp4", make_tone(sample["base"] / "q.wav", -30.0))
    code, found = run_media_check(video)
    assert code == 1
    assert_only_fails(found, "loudness")
    assert "media_normalise.py" in found["loudness"][1]


def test_hot_audio_fails_true_peak(sample: dict[str, Path]) -> None:
    hot = make_tone(sample["base"] / "hot.wav", -16.0)
    loud = sample["base"] / "hot2.wav"
    run_ffmpeg("-i", hot, "-af", "volume=14dB", loud)
    code, found = run_media_check(make_video(sample["base"] / "hot.mp4", loud))
    assert code == 1
    assert found["true-peak"][0] == "FAIL"
    assert "dBTP" in found["true-peak"][1]


def test_black_middle_fails_black(sample: dict[str, Path]) -> None:
    code, found = run_media_check(
        make_video(sample["base"] / "black.mp4", sample["base"] / "narration.wav", middle="black")
    )
    assert code == 1
    assert_only_fails(found, "black")


def test_black_middle_with_a_small_mark_fails_black_on_a_default_brand(
    sample: dict[str, Path],
) -> None:
    # A 32 px box is 0.1% of the picture: more than the content share a black-brand title may have.
    video = make_video(
        sample["base"] / "black-mark.mp4",
        sample["base"] / "narration.wav",
        middle="black",
        middle_mark=True,
    )
    code, found = run_media_check(video)
    assert code == 1
    assert_only_fails(found, "black")
    assert "98% or more of the picture is black" in found["black"][1]


def test_black_middle_fails_black_on_a_black_brand(sample: dict[str, Path]) -> None:
    video = make_video(
        sample["base"] / "black-brand-black.mp4",
        sample["base"] / "narration.wav",
        title="0x000000",
        middle="black",
        word="Acme",
    )
    brand = sample["base"] / "black-brand-for-black.toml"
    brand.write_text(BLACK_BRAND)
    code, found = run_media_check(video, "--brand", brand)
    assert code == 1
    assert_only_fails(found, "black")


def test_default_palette_video_fails_the_frames_of_a_dark_blue_brand(
    sample: dict[str, Path],
) -> None:
    # #0B1F33 is 19 steps from #1E2124 in red: inside the drawn-pixel tolerance, outside the background one.
    brand = sample["base"] / "dark-blue.toml"
    brand.write_text('[frames]\nbackground = "#0B1F33"\n')
    code, found = run_media_check(sample["video"], "--brand", brand)
    assert code == 1
    assert [k for k, v in found.items() if v[0] == "FAIL"] == ["title-frame", "end-frame"], found


def apply_printed_fix(
    detail: str, names: dict[str, str | Path] | None = None
) -> subprocess.CompletedProcess[str]:
    """Run the command printed after `fix: ` as an argument list, with `names` substituted word for word."""
    assert "fix: " in detail, detail
    words = shlex.split(detail.split("fix: ", 1)[1])
    words = [str(names.get(w, w)) if names else w for w in words]
    if words[0] == "python3":
        words[0] = sys.executable
    done = subprocess.run(words, capture_output=True, text=True, timeout=300, check=False)
    assert done.returncode == 0, f"{words}\n{done.stdout}{done.stderr}"
    return done


def make_hot_pink_video(path: Path) -> Path:
    """Pink noise at 0.9 behind a still picture, at ffmpeg's default AAC bitrate (a reviewer's file)."""
    run_ffmpeg(
        *("-f", "lavfi", "-i"),
        "color=c=0x1E2124:s=1280x720:r=10:d=20,drawbox=x=96:y=300:w=800:h=100:color=white:t=fill",
        *("-f", "lavfi", "-i", "anoisesrc=d=20:c=pink:a=0.5"),
        *("-filter_complex", "[1:a]volume=0.9,aresample=48000[a]", "-map", "0:v", "-map", "[a]"),
        *("-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", "-c:a", "aac"),
        *("-movflags", "+faststart", path),
    )
    return path


def make_loud_video(sample: dict[str, Path], name: str) -> Path:
    loud = sample["base"] / f"{name}.wav"
    run_ffmpeg("-i", make_tone(sample["base"] / f"{name}-t.wav", -16.0), "-af", "volume=14dB", loud)
    return make_video(sample["base"] / f"{name}.mp4", loud)


@pytest.mark.parametrize("case", ["quiet", "plus-14-db", "pink-default-aac", "odd-path"])
def test_printed_fix_makes_the_check_pass(sample: dict[str, Path], case: str) -> None:
    base = sample["base"]
    if case == "quiet":
        video = make_video(base / "fix-quiet.mp4", make_tone(base / "fq.wav", -30.0))
    elif case == "plus-14-db":
        video = make_loud_video(sample, "fix-loud")
    elif case == "pink-default-aac":
        video = make_hot_pink_video(base / "fix-hot.mp4")
    else:
        folder = base / "it's a folder"
        folder.mkdir()
        video = make_video(folder / "my demo.mp4", make_tone(base / "fo.wav", -30.0))
    _, found = run_media_check(video)
    failing = [c for c in ("loudness", "true-peak") if found[c][0] == "FAIL"]
    assert failing, found
    apply_printed_fix(found[failing[0]][1])
    code, after = run_media_check(video)
    assert code == 0, after
    assert after["loudness"][0] == after["true-peak"][0] == "PASS", after


def test_printed_faststart_fix_makes_the_check_pass(sample: dict[str, Path]) -> None:
    slow = sample["base"] / "fix-slow.mp4"
    run_ffmpeg("-i", sample["video"], "-c", "copy", slow)
    _, found = run_media_check(slow)
    fixed = sample["base"] / "fix-slow-fixed.mp4"
    apply_printed_fix(found["container"][1], {"in.mp4": slow, "out.mp4": fixed})
    code, after = run_media_check(fixed)
    assert code == 0, after


def make_captioned_copy(source: Path, path: Path, faststart: bool = True) -> Path:
    """`source` with two mov_text caption tracks (eng, spa), the other streams copied."""
    srt = []
    for name, text in (("en", "Hello captions"), ("es", "Hola subtitulos")):
        srt.append(path.parent / f"{path.stem}-{name}.srt")
        srt[-1].write_text(f"1\n00:00:01,000 --> 00:00:03,000\n{text}\n")
    run_ffmpeg(
        *("-i", source, "-i", srt[0], "-i", srt[1], "-map", "0", "-map", "1", "-map", "2"),
        *("-c", "copy", "-c:s", "mov_text", "-metadata:s:s:0", "language=eng"),
        *("-metadata:s:s:1", "language=spa", *(["-movflags", "+faststart"] if faststart else [])),
        path,
    )
    return path


def list_stream_names(path: Path) -> list[str]:
    """`codec_type/codec_name` of every stream, in order."""
    return [f"{s['codec_type']}/{s['codec_name']}" for s in media_check.probe(path)["streams"]]


def test_printed_faststart_fix_keeps_the_captions(sample: dict[str, Path]) -> None:
    slow = make_captioned_copy(sample["video"], sample["base"] / "fix-slow-captions.mp4", False)
    _, found = run_media_check(slow)
    assert found["container"][0] == "FAIL" and "faststart" in found["container"][1], found
    fixed = sample["base"] / "fix-slow-captions-fixed.mp4"
    apply_printed_fix(found["container"][1], {"in.mp4": slow, "out.mp4": fixed})
    code, after = run_media_check(fixed)
    assert code == 0, after
    assert list_stream_names(fixed).count("subtitle/mov_text") == 2


def make_two_audio_copy(sample: dict[str, Path], name: str, captions: bool = False) -> Path:
    """The good video plus a second AAC track 30 dB louder (a second language, a commentary)."""
    base = sample["base"]
    hot = base / f"{name}-hot.wav"
    run_ffmpeg("-i", make_tone(base / f"{name}-t.wav", -16.0), "-af", "volume=30dB", hot)
    path = base / f"{name}.mp4"
    run_ffmpeg(
        *("-i", sample["video"], "-i", hot, "-map", "0", "-map", "1:a"),
        *("-c", "copy", "-c:a:1", "aac", "-movflags", "+faststart", path),
    )
    return make_captioned_copy(path, base / f"{name}-captioned.mp4", False) if captions else path


def test_a_second_audio_stream_fails_container_and_is_not_reported_as_measured(
    sample: dict[str, Path],
) -> None:
    code, found = run_media_check(make_two_audio_copy(sample, "two-hot"))
    assert code == 1
    assert_only_fails(found, "container")
    assert "2 audio streams" in found["container"][1] and "0:a:1 is aac" in found["container"][1]
    for check in ("loudness", "true-peak", "audio-silent"):
        assert found[check][0] == "SKIP" and found[check][1].startswith("not run:"), found
        assert "2 audio streams" in found[check][1]


def test_printed_one_audio_fix_makes_the_check_pass(sample: dict[str, Path]) -> None:
    two = make_two_audio_copy(sample, "two-fix", captions=True)
    _, found = run_media_check(two)
    assert found["container"][1].count("fix: ") == 1, found
    fixed = sample["base"] / "two-fix-fixed.mp4"
    apply_printed_fix(found["container"][1], {"in.mp4": two, "out.mp4": fixed})
    code, after = run_media_check(fixed)
    assert code == 0, after
    names = list_stream_names(fixed)
    assert names.count("audio/aac") == 1 and names.count("subtitle/mov_text") == 2, names


def test_a_second_video_stream_fails_container_and_is_not_reported_as_measured(
    sample: dict[str, Path],
) -> None:
    two = sample["base"] / "two-pictures.mp4"
    run_ffmpeg(
        *("-i", sample["video"], "-map", "0:v", "-map", "0:v", "-map", "0:a", "-c", "copy"),
        *("-movflags", "+faststart", two),
    )
    code, found = run_media_check(two)
    assert code == 1
    assert_only_fails(found, "container")
    assert "2 video streams" in found["container"][1]
    for check in ("resolution", "black", "freeze", "title-frame", "end-frame"):
        assert found[check][0] == "SKIP" and found[check][1].startswith("not run:"), found
        assert "2 video streams" in found[check][1]


def test_captions_and_cover_art_do_not_fail_any_check(sample: dict[str, Path]) -> None:
    base = sample["base"]
    cover = base / "cover.png"
    run_ffmpeg("-f", "lavfi", "-i", "color=c=red:s=320x180", "-frames:v", "1", cover)
    covered = base / "covered.mp4"
    run_ffmpeg(
        *("-i", sample["video"], "-i", cover, "-map", "0", "-map", "1", "-c", "copy"),
        *("-disposition:v:1", "attached_pic", "-movflags", "+faststart", covered),
    )
    both = make_captioned_copy(covered, base / "covered-captioned.mp4")
    code, found = run_media_check(both, "--manifest", sample["manifest"])
    assert code == 0, found
    assert {k: v[0] for k, v in found.items()} == {k: "PASS" for k in ALL_IDS}
    assert list_stream_names(both).count("subtitle/mov_text") == 2


def make_deck(base: Path, name: str, colours: tuple[str, str, str]) -> Path:
    """Three slides held 4 s each (1 frame per 4 s) over a 12 s tone at the bars."""
    for number, colour in enumerate(colours, 1):
        run_ffmpeg(
            *("-f", "lavfi", "-i"),
            f"color=c={colour}:s=1280x720,drawbox=x=160:y=300:w=640:h=120:color={TEXT}:t=fill",
            *("-frames:v", "1", base / f"{name}-{number}.png"),
        )
    path = base / f"{name}.mp4"
    run_ffmpeg(
        *("-framerate", "1/4", "-i", base / f"{name}-%d.png"),
        *("-i", make_tone(base / f"{name}.wav", -16.0, seconds=12)),
        *("-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "320k"),
        *("-movflags", "+faststart", path),
    )
    return path


def test_frame_checks_read_the_slide_on_screen_at_a_low_frame_rate(sample: dict[str, Path]) -> None:
    deck = make_deck(sample["base"], "deck-good", (BACKGROUND, "white", BACKGROUND))
    code, found = run_media_check(deck)
    assert code == 0, found
    assert found["title-frame"][0] == found["end-frame"][0] == "PASS"


def test_a_wrong_title_slide_fails_at_a_low_frame_rate(sample: dict[str, Path]) -> None:
    deck = make_deck(sample["base"], "deck-bad-title", ("white", BACKGROUND, BACKGROUND))
    code, found = run_media_check(deck)
    assert code == 1
    assert_only_fails(found, "title-frame")


def test_frame_checks_pass_when_the_timestamps_do_not_start_at_zero(
    sample: dict[str, Path],
) -> None:
    shifted = sample["base"] / "shifted.mp4"
    run_ffmpeg(
        "-i",
        sample["video"],
        "-c",
        "copy",
        "-output_ts_offset",
        "0.25",
        "-movflags",
        "+faststart",
        shifted,
    )
    assert float(media_check.probe(shifted)["format"]["start_time"]) > 0
    code, found = run_media_check(shifted)
    assert code == 0, found


def test_a_picture_that_ends_before_the_audio_fails_end_frame(sample: dict[str, Path]) -> None:
    base = sample["base"]
    path = base / "short-picture.mp4"
    run_ffmpeg(
        *("-f", "lavfi", "-i"),
        f"color=c={BACKGROUND}:s=1280x720:r=2:d=6,drawbox=x=160:y=300:w=640:h=120:color={TEXT}:t=fill",
        *("-i", make_tone(base / "long-tone.wav", -16.0, seconds=12)),
        *("-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "320k"),
        *("-movflags", "+faststart", path),
    )
    code, found = run_media_check(path)
    assert code == 1
    assert found["end-frame"][0] == "FAIL", found
    assert "picture may end before the audio" in found["end-frame"][1]


def test_printed_line_spread_fix_makes_the_check_pass(sample: dict[str, Path]) -> None:
    quiet = make_tone(sample["base"] / "fix-line-quiet.wav", -22.0)
    manifest = write_manifest(
        sample["base"] / "fix-spread.json", {"source": "user"}, [sample["a"], quiet]
    )
    _, found = run_media_check(sample["video"], "--manifest", manifest)
    assert found["line-spread"][0] == "FAIL", found
    assert "media_normalise.py" in found["line-spread"][1]
    apply_printed_fix(found["line-spread"][1])
    code, after = run_media_check(sample["video"], "--manifest", manifest)
    assert code == 0, after


@pytest.mark.parametrize(
    ("size", "passes"),
    [
        ((1280, 720), True),
        ((1080, 1920), True),
        ((1080, 1080), True),
        ((720, 1280), True),
        ((640, 1136), False),
        ((1024, 576), False),
    ],
)
def test_resolution_is_judged_on_the_shorter_side(
    sample: dict[str, Path], size: tuple[int, int], passes: bool
) -> None:
    video = make_video(
        sample["base"] / f"size-{size[0]}x{size[1]}.mp4",
        sample["base"] / "narration.wav",
        size=size,
    )
    _, found = run_media_check(video)
    assert found["resolution"][0] == ("PASS" if passes else "FAIL"), found["resolution"]
    if not passes:
        assert f"shorter side is {min(size)} px" in found["resolution"][1]


def test_webm_fails_container(sample: dict[str, Path]) -> None:
    webm = sample["base"] / "clip.webm"
    run_ffmpeg(
        *("-i", sample["video"], "-c:v", "libvpx-vp9", "-deadline", "realtime", "-cpu-used", "8"),
        *("-c:a", "libopus", webm),
    )
    code, found = run_media_check(webm)
    assert code == 1
    assert found["container"][0] == "FAIL" and "not MP4" in found["container"][1]


def test_no_faststart_fails_container(sample: dict[str, Path]) -> None:
    slow = sample["base"] / "slow.mp4"
    run_ffmpeg("-i", sample["video"], "-c", "copy", slow)
    code, found = run_media_check(slow)
    assert code == 1
    assert_only_fails(found, "container")
    assert "-movflags +faststart" in found["container"][1]


def test_wrong_background_fails_title_frame(sample: dict[str, Path]) -> None:
    video = make_video(
        sample["base"] / "blue.mp4", sample["base"] / "narration.wav", title="0x2040A0"
    )
    code, found = run_media_check(video)
    assert code == 1
    assert found["title-frame"][0] == "FAIL"
    assert found["end-frame"][0] == "FAIL"


def test_lines_six_lu_apart_fail_line_spread(sample: dict[str, Path]) -> None:
    quiet = make_tone(sample["base"] / "line_quiet.wav", -22.0)
    manifest = write_manifest(
        sample["base"] / "spread.json", {"source": "user"}, [sample["a"], quiet]
    )
    code, found = run_media_check(sample["video"], "--manifest", manifest)
    assert code == 1
    assert_only_fails(found, "line-spread")


def test_silent_video_needs_a_recorded_reason(sample: dict[str, Path]) -> None:
    silent = make_silent_copy(sample["video"], sample["base"] / "silent.mp4")
    slide = sample["base"] / "slide.png"
    slide.write_bytes(b"not a real picture; the manifest check only needs the file to exist")
    unexplained = write_manifest(sample["base"] / "m1.json", {"source": "none"}, [], [slide])
    code, found = run_media_check(silent, "--manifest", unexplained)
    assert code == 1 and found["audio-silent"][0] == "FAIL"
    explained = write_manifest(
        sample["base"] / "m2.json",
        {"source": "none", "reason": "no text-to-speech tool installed"},
        [],
        [slide],
    )
    code, found = run_media_check(silent, "--manifest", explained)
    assert code == 0, found
    assert found["audio-silent"][0] == "PASS"
    assert found["loudness"][0] == found["true-peak"][0] == "SKIP"


def test_freeze_limit_is_configurable(sample: dict[str, Path]) -> None:
    code, found = run_media_check(sample["video"], "--max-freeze", "1")
    assert code == 1 and found["freeze"][0] == "FAIL"


def test_missing_ffmpeg_reports_every_check_not_run_and_exits_127(tmp_path: Path) -> None:
    video = tmp_path / "any.mp4"
    video.write_bytes(b"x")
    empty = tmp_path / "bin"
    empty.mkdir()
    code, found = run_media_check(video, env_path=str(empty))
    assert code == 127
    assert list(found) == ALL_IDS
    assert len(ALL_IDS) == 12 and ALL_IDS[3] == "manifest"
    assert {v[0] for v in found.values()} == {"SKIP"}


def test_flat_colour_title_and_end_fail_frame_checks(sample: dict[str, Path]) -> None:
    flat = make_video(sample["base"] / "flat.mp4", sample["base"] / "narration.wav", content=False)
    code, found = run_media_check(flat)
    assert code == 1
    for check_id in ("title-frame", "end-frame"):
        assert found[check_id][0] == "FAIL", found
        assert "only the background colour: no title/end content" in found[check_id][1]
    assert [k for k, v in found.items() if v[0] == "FAIL"] == ["title-frame", "end-frame"]


def make_line_manifest(base: Path, name: str, lines: list[Path]) -> Path:
    return write_manifest(base / name, {"source": "user"}, lines)


def test_silent_line_fails_line_spread(sample: dict[str, Path]) -> None:
    silent = sample["base"] / "line_silent.wav"
    run_ffmpeg("-f", "lavfi", "-i", "anullsrc=r=48000:cl=mono", "-t", "4", silent)
    manifest = make_line_manifest(sample["base"], "silent.json", [sample["a"], sample["b"], silent])
    code, found = run_media_check(sample["video"], "--manifest", manifest)
    assert code == 1
    assert_only_fails(found, "line-spread")
    assert "line_silent.wav is silent" in found["line-spread"][1]


def test_unreadable_line_fails_line_spread(sample: dict[str, Path]) -> None:
    broken = sample["base"] / "line_broken.wav"
    broken.write_text("this is not audio")
    manifest = make_line_manifest(sample["base"], "broken.json", [sample["a"], sample["b"], broken])
    code, found = run_media_check(sample["video"], "--manifest", manifest)
    assert code == 1
    assert_only_fails(found, "line-spread")
    assert "line_broken.wav" in found["line-spread"][1]


def test_short_lines_skip_line_spread(sample: dict[str, Path]) -> None:
    lines = []
    for seconds in ("0.2", "0.3"):
        line = sample["base"] / f"short_{seconds}.wav"
        run_ffmpeg("-f", "lavfi", "-i", f"sine=f=440:d={seconds}:r=48000", "-ac", "1", line)
        lines.append(line)
    manifest = make_line_manifest(sample["base"], "short.json", lines)
    code, found = run_media_check(sample["video"], "--manifest", manifest)
    assert code == 0, found
    assert found["line-spread"][0] == "SKIP"
    assert "short_0.2.wav" in found["line-spread"][1]
    assert "short_0.3.wav" in found["line-spread"][1]


def test_missing_slide_or_music_fails_manifest(sample: dict[str, Path]) -> None:
    manifest = sample["base"] / "absent.json"
    manifest.write_text(
        json.dumps(
            {
                "voice": {"source": "user"},
                "music": "bed-missing.mp3",
                "sections": [{"slide": "slide-missing.png", "voiceover": str(sample["a"])}],
            }
        )
    )
    code, found = run_media_check(sample["video"], "--manifest", manifest)
    assert code == 1
    assert_only_fails(found, "manifest")
    assert "slide-missing.png" in found["manifest"][1] and "bed-missing.mp3" in found["manifest"][1]
    assert "a.wav" not in found["manifest"][1]
    assert (
        found["line-spread"][0] == "SKIP"
    )  # one line only: nothing to compare, and it is not a pass


def test_a_listed_path_that_cannot_be_looked_at_fails_as_missing_without_a_traceback(
    sample: dict[str, Path],
) -> None:
    # A name over the file system's limit makes stat fail with ENAMETOOLONG, not "not found".
    manifest = sample["base"] / "too-long.json"
    manifest.write_text(
        json.dumps(
            {
                "voice": {"source": "user"},
                "sections": [{"slide": "s" * 5_000 + ".png", "voiceover": "v" * 5_000 + ".wav"}],
            }
        )
    )
    done = run_media_check_raw(sample["video"], "--manifest", manifest)
    assert "Traceback" not in done.stderr, done.stderr
    assert done.returncode == 1, done.stdout
    lines = done.stdout.splitlines()
    assert [line.split(" ", 2)[1] for line in lines] == ALL_IDS
    by_id = {line.split(" ", 2)[1]: line for line in lines}
    assert by_id["manifest"].startswith("FAIL manifest 2 of 2 listed files do not exist")
    assert by_id["line-spread"].startswith("FAIL line-spread ")
    assert "does not exist" in by_id["line-spread"]


def test_no_manifest_skips_manifest_check(sample: dict[str, Path]) -> None:
    code, found = run_media_check(sample["video"])
    assert code == 0
    assert found["manifest"] == ("SKIP", "not run: no manifest")


def test_manifest_with_wrong_types_fails_without_traceback(sample: dict[str, Path]) -> None:
    for text in ('{"sections": "x"}', '{"sections": [{"voiceover": 5}]}'):
        manifest = sample["base"] / "wrong.json"
        manifest.write_text(text)
        done = run_media_check_raw(sample["video"], "--manifest", manifest)
        assert "Traceback" not in done.stderr, text
        assert done.returncode == 1, text
        assert [ln for ln in done.stdout.splitlines() if ln.startswith("FAIL manifest ")], text


def test_bad_inputs_exit_nonzero_with_a_one_line_message(sample: dict[str, Path]) -> None:
    base = sample["base"]
    broken = base / "not-json.json"
    broken.write_text("{nope")
    nested = base / "nested.json"
    nested.write_text("[" * 200_000)
    cases: list[tuple[Path, list[str | Path]]] = [
        (base / "nonexistent.mp4", []),
        (sample["video"], ["--manifest", base / "nonexistent.json"]),
        (sample["video"], ["--manifest", broken]),
        (sample["video"], ["--manifest", nested]),
        (base / ("x" * 5_000 + ".mp4"), []),
        (sample["video"], ["--manifest", base / ("x" * 5_000 + ".json")]),
    ]
    for video, args in cases:
        done = run_media_check_raw(video, *args)
        assert done.returncode == 2, (video, args)
        assert "Traceback" not in done.stderr
        assert len(done.stderr.strip().splitlines()) == 1, done.stderr


def test_empty_palette_colour_uses_the_default_in_media_check(sample: dict[str, Path]) -> None:
    mine = sample["base"] / "empty-palette.toml"
    mine.write_text('[palette]\nbackground = ""\n')
    done = run_media_check_raw(sample["video"], "--brand", mine)
    assert "Traceback" not in done.stderr
    assert done.returncode == 0, done.stdout + done.stderr


def test_no_brand_file_falls_back_to_template(sample: dict[str, Path], tmp_path: Path) -> None:
    """The command MEDIA-005 tells a reviewer to run must work in a repository with no brand file."""
    pack = tomllib.loads((SKILL / "references" / "standards" / "media.toml").read_text())
    check = next(r["check"] for r in pack["rule"] if r["id"] == "MEDIA-005")
    command = check[check.index("media_check.py") : check.index("`", check.index("media_check.py"))]
    arguments = shlex.split(command.replace("<name>", "demo"))[1:]
    shutil.copy(sample["video"], tmp_path / "demo.mp4")
    (tmp_path / "assets" / "slides").mkdir(parents=True)
    (tmp_path / "assets" / "audio").mkdir()
    (tmp_path / "assets" / "slides" / "01.png").write_bytes(b"a picture")
    shutil.copy(sample["a"], tmp_path / "assets" / "audio" / "01.wav")
    (tmp_path / "assets" / "manifest.json").write_text(
        json.dumps(
            {
                "voice": {"source": "user"},
                "sections": [{"slide": "assets/slides/01.png", "voiceover": "assets/audio/01.wav"}],
            }
        )
    )
    done = subprocess.run(
        [sys.executable, str(CHECKS / "media_check.py"), *arguments],
        capture_output=True,
        text=True,
        cwd=tmp_path,
        timeout=300,
        check=False,
    )
    assert not (tmp_path / ".review-loop").exists()
    assert done.returncode == 0, f"{command}\n{done.stdout}{done.stderr}"


@pytest.mark.parametrize("value", ["-5", "0", "nan", "inf"])
def test_bad_max_freeze_exits_2_with_one_line(sample: dict[str, Path], value: str) -> None:
    done = run_media_check_raw(sample["video"], "--max-freeze", value)
    assert done.returncode == 2
    assert len(done.stderr.strip().splitlines()) == 1, done.stderr
    assert "--max-freeze" in done.stderr
    assert "PASS" not in done.stdout


FAKE_FFMPEG = Path(__file__).parent / "fakes" / "ffmpeg.py"


def run_with_failing_ffmpeg(
    video: Path, fail_on: str, tmp_path: Path, *args: str | Path
) -> tuple[int, dict[str, tuple[str, str]]]:
    """Run media_check with an `ffmpeg` first on PATH that exits 1 for any argument containing `fail_on`."""
    real = shutil.which("ffmpeg")
    assert real, "ffmpeg must be on PATH"
    bin_dir = tmp_path / "fake-bin"
    bin_dir.mkdir()
    (bin_dir / "ffmpeg").symlink_to(FAKE_FFMPEG)
    done = subprocess.run(
        [sys.executable, str(CHECKS / "media_check.py"), str(video), *map(str, args)],
        capture_output=True,
        text=True,
        cwd=video.parent,
        env={
            **os.environ,
            "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}",
            "FAKE_FFMPEG_REAL": real,
            "FAKE_FFMPEG_FAIL_ON": fail_on,
        },
        timeout=300,
        check=False,
    )
    found: dict[str, tuple[str, str]] = {}
    for line in done.stdout.splitlines():
        status, check_id, detail = (line + " ").split(" ", 2)
        found[check_id] = (status, detail.strip())
    return done.returncode, found


def test_refused_blackdetect_fails_black_and_freeze(
    sample: dict[str, Path], tmp_path: Path
) -> None:
    code, found = run_with_failing_ffmpeg(sample["video"], "blackdetect", tmp_path)
    assert code == 1
    for check_id in ("black", "freeze"):
        assert found[check_id][0] == "FAIL" and "could not run" in found[check_id][1], found


def test_failed_loudness_measurement_fails_instead_of_passing_as_silent(
    sample: dict[str, Path], tmp_path: Path
) -> None:
    manifest = write_manifest(
        sample["base"] / "none.json",
        {"source": "none", "reason": "recorded, not narrated"},
        [],
        [sample["base"] / "narration.wav"],
    )
    code, found = run_with_failing_ffmpeg(
        sample["video"], "ebur128", tmp_path, "--manifest", manifest
    )
    assert code == 1
    for check_id in ("loudness", "true-peak", "audio-silent"):
        assert found[check_id][0] == "FAIL" and "could not run" in found[check_id][1], found


def test_manifest_in_another_shape_fails(sample: dict[str, Path]) -> None:
    manifest = sample["base"] / "reviewer.json"
    manifest.write_text(
        json.dumps(
            {
                "voice": {"source": "user"},
                "slides": [str(sample["base"] / "narration.wav")],
                "lines": [str(sample["a"]), str(sample["b"])],
            }
        )
    )
    code, found = run_media_check(sample["video"], "--manifest", manifest)
    assert code == 1
    assert found["manifest"][0] == "FAIL"
    assert "slides" in found["manifest"][1] and "--help" in found["manifest"][1]


def test_narrated_manifest_without_voiceover_files_fails_line_spread(
    sample: dict[str, Path],
) -> None:
    manifest = write_manifest(
        sample["base"] / "no-lines.json",
        {"source": "default-tts", "name": "x", "reason": "test"},
        [],
        [sample["base"] / "narration.wav"],
    )
    code, found = run_media_check(sample["video"], "--manifest", manifest)
    assert code == 1
    assert found["line-spread"][0] == "FAIL" and "voiceover" in found["line-spread"][1]


def test_unknown_voice_source_or_missing_reason_fails_manifest(sample: dict[str, Path]) -> None:
    slide = [sample["base"] / "narration.wav"]
    for voice in ({"source": "robot", "reason": "x"}, {"source": "default-tts", "name": "n"}):
        manifest = write_manifest(sample["base"] / "voice.json", voice, [sample["a"]], slide)
        code, found = run_media_check(sample["video"], "--manifest", manifest)
        assert code == 1, voice
        assert found["manifest"][0] == "FAIL" and "voice." in found["manifest"][1], voice


def test_relative_manifest_paths_resolve_against_the_video_directory(
    sample: dict[str, Path], tmp_path: Path
) -> None:
    package = tmp_path / "package"
    (package / "assets").mkdir(parents=True)
    shutil.copy(sample["video"], package / "demo.mp4")
    shutil.copy(sample["a"], package / "assets" / "a.wav")
    (package / "assets" / "slide.png").write_bytes(b"a picture")
    (package / "assets" / "manifest.json").write_text(
        json.dumps(
            {
                "voice": {"source": "user"},
                "sections": [{"slide": "assets/slide.png", "voiceover": "assets/a.wav"}],
            }
        )
    )
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    outputs = []
    for cwd in (package, elsewhere):
        done = subprocess.run(
            [sys.executable, str(CHECKS / "media_check.py"), str(package / "demo.mp4")],
            capture_output=True,
            text=True,
            cwd=cwd,
            timeout=300,
            check=False,
        )
        assert done.returncode == 0, done.stdout + done.stderr
        outputs.append(done.stdout)
    assert outputs[0] == outputs[1]


def test_help_describes_the_manifest_and_the_exit_codes() -> None:
    helped = subprocess.run(
        [sys.executable, str(CHECKS / "media_check.py"), "--help"],
        capture_output=True,
        text=True,
        check=False,
    )
    for word in ("sections", "voiceover", "slide", "Exit 0", "Exit 1", "Exit 2", "Exit 127"):
        assert word in helped.stdout, word
    for key in media_check.MANIFEST_FIELDS:
        assert key in helped.stdout, key


def test_silent_on_purpose_is_not_applicable_for_the_three_loudness_checks(
    sample: dict[str, Path],
) -> None:
    silent = make_silent_copy(sample["video"], sample["base"] / "silent-valid.mp4")
    slide = sample["base"] / "slide.png"
    slide.write_bytes(b"a picture")
    manifest = write_manifest(
        sample["base"] / "silent-valid.json",
        {"source": "none", "reason": "no text-to-speech tool installed"},
        [],
        [slide],
    )
    code, found = run_media_check(silent, "--manifest", manifest)
    assert code == 0, found
    for check_id in ("loudness", "true-peak", "line-spread"):
        assert found[check_id][0] == "SKIP", found
        assert found[check_id][1].startswith("not applicable"), found


def test_music_only_video_passes_loudness_and_true_peak(sample: dict[str, Path]) -> None:
    music = (
        sample["base"] / "narration.wav"
    )  # a stand-in for a real music file: only its path matters
    manifest = sample["base"] / "music.json"
    manifest.write_text(
        json.dumps(
            {
                "voice": {"source": "none", "reason": "music only, no narration"},
                "music": str(music),
                "sections": [{"slide": str(music)}],
            }
        )
    )
    code, found = run_media_check(sample["video"], "--manifest", manifest)
    assert code == 0, found
    assert found["loudness"][0] == found["true-peak"][0] == "PASS"
    assert found["line-spread"][0] == "SKIP" and found["line-spread"][1].startswith(
        "not applicable"
    )


def test_exit_127_details_say_not_run(tmp_path: Path) -> None:
    video = tmp_path / "any.mp4"
    video.write_bytes(b"x")
    empty = tmp_path / "bin"
    empty.mkdir()
    _, found = run_media_check(video, env_path=str(empty))
    assert all(detail.startswith("not run:") for _, detail in found.values()), found


@pytest.mark.parametrize(
    ("title", "ink", "word", "word_px", "brand"),
    [
        (BACKGROUND, TEXT, "Acme", 72, None),
        ("0x000000", TEXT, None, 72, "#000000"),
        ("0x000000", TEXT, "Acme", 72, "#000000"),
        ("0xFFFFFF", "0x000000", "Acme", 72, "#FFFFFF"),
        ("0x000000", TEXT, "Acme", 28, "#000000"),
        ("0x070707", TEXT, "Acme", 72, "#070707"),
        ("0x080808", TEXT, "Acme", 72, "#080808"),
        ("0x000033", TEXT, "Acme", 72, "#000033"),
    ],
    ids=[
        "default-word",
        "black-box",
        "black-word",
        "white-word",
        "black-small-word",
        "near-black-070707",
        "dark-080808",
        "dark-blue-000033",
    ],
)
def test_title_and_end_frames_pass_on_any_background(
    sample: dict[str, Path],
    title: str,
    ink: str,
    word: str | None,
    word_px: int,
    brand: str | None,
) -> None:
    video = make_video(
        sample["base"] / f"frames-{title}-{word}-{word_px}.mp4",
        sample["base"] / "narration.wav",
        title=title,
        ink=ink,
        word=word,
        word_px=word_px,
        content=word is None,
    )
    args: list[str | Path] = []
    if brand:
        brand_file = sample["base"] / f"brand-{brand[1:]}.toml"
        brand_file.write_text(f'[palette]\nbackground = "{brand}"\n')
        args = ["--brand", brand_file]
    code, found = run_media_check(video, *args)
    assert code == 0, found
    for check_id in ("title-frame", "end-frame", "black"):
        assert found[check_id][0] == "PASS", found


# ---- worked example ------------------------------------------------------------------------------


def test_committed_check_output_matches_the_committed_video() -> None:
    example = MAKE_DEMO.parent
    done = subprocess.run(
        [sys.executable, str(CHECKS / "media_check.py"), "schema-check-demo.mp4"],
        capture_output=True,
        text=True,
        cwd=example,
        timeout=300,
        check=False,
    )
    assert done.returncode == 0, done.stdout + done.stderr
    assert done.stdout == (example / "CHECK.txt").read_text()


@pytest.mark.parametrize(
    "brand_text",
    [None, '[brand]\nname = "Acme"\n', BLACK_BRAND],
    ids=["no-brand", "name-only", "black"],
)
def test_make_demo_builds_a_video_that_passes_media_check(
    tmp_path: Path, brand_text: str | None
) -> None:
    out = tmp_path / "demo"
    brand_args: list[str] = []
    if brand_text is not None:
        (tmp_path / "brand.toml").write_text(brand_text)
        brand_args = ["--brand", str(tmp_path / "brand.toml")]
    done = subprocess.run(
        [sys.executable, str(MAKE_DEMO), str(out), *brand_args],
        capture_output=True,
        text=True,
        cwd=tmp_path,
        timeout=300,
    )
    assert done.returncode == 0, done.stdout + done.stderr
    assert not [line for line in done.stdout.splitlines() if line.startswith("FAIL")]
    manifest = json.loads((out / "assets" / "manifest.json").read_text())
    assert manifest["voice"]["source"] in ("default-tts", "none", "user")
    assert manifest["command"].startswith("ffmpeg ") and "+faststart" in manifest["command"]
    assert done.stdout.endswith((out / "CHECK.txt").read_text())


# ---- make_demo with each kind of voice -----------------------------------------------------------

PEAKY_VOICE = Path(__file__).parent / "fakes" / "peaky_voice.py"
PEAKY_COMMAND = f"{shlex.quote(sys.executable)} {shlex.quote(str(PEAKY_VOICE))} {{out}} {{text}}"
# The espeak-ng case is collected only where espeak-ng is installed: a skip marker would hide it, and
# the repository's gate rejects added skips. The peaky-voice test below covers the levelling everywhere,
# and CI installs espeak-ng (.github/workflows/checks.yml), so the case runs there.
ESPEAK_COMMAND = ["espeak-ng -w {out} {text}"] if shutil.which("espeak-ng") else []


def build_demo_with_voice(
    tmp_path: Path, command: str, env: dict[str, str] | None = None
) -> tuple[subprocess.CompletedProcess[str], Path]:
    """Run make_demo with `command` as the brand's voice.tts_command; return the process and the package."""
    (tmp_path / "brand.toml").write_text(f"[voice]\ntts_command = {json.dumps(command)}\n")
    out = tmp_path / "demo"
    done = subprocess.run(
        [sys.executable, str(MAKE_DEMO), str(out), "--brand", str(tmp_path / "brand.toml")],
        capture_output=True,
        text=True,
        cwd=tmp_path,
        env=env,
        timeout=600,
        check=False,
    )
    return done, out


def test_the_peaky_voice_has_a_peak_far_above_its_loudness(tmp_path: Path) -> None:
    line = tmp_path / "line.wav"
    subprocess.run(
        [sys.executable, str(PEAKY_VOICE), str(line), "A line of speech for the test."],
        check=True,
        timeout=60,
    )
    lufs, peak = media_check.measure_loudness(line)
    assert peak - lufs >= 18, (lufs, peak)


@pytest.mark.parametrize(
    "command", [PEAKY_COMMAND, *ESPEAK_COMMAND], ids=lambda c: c.split()[0][-12:]
)
def test_make_demo_meets_the_bars_with_a_voice_whose_peaks_are_far_above_its_loudness(
    tmp_path: Path, command: str
) -> None:
    done, out = build_demo_with_voice(tmp_path, command)
    assert done.returncode == 0, done.stdout + done.stderr
    assert not [line for line in done.stdout.splitlines() if line.startswith("FAIL")]
    manifest = json.loads((out / "assets" / "manifest.json").read_text())
    assert manifest["voice"]["source"] == "user"
    assert "alimiter" in manifest["command"]
    lufs, peak = media_check.measure_loudness(out / "schema-check-demo.mp4")
    assert abs(lufs - media_check.TARGET_LUFS) <= media_check.LUFS_TOLERANCE
    assert peak <= media_check.MAX_TRUE_PEAK


def test_make_demo_with_only_ffmpeg_on_path_uses_flite_or_stays_silent(tmp_path: Path) -> None:
    """No say, piper or espeak-ng: the build takes flite where ffmpeg has it, else a silent video."""
    require_ffmpeg()
    # fc-match only where it exists: make_demo does not need it.
    tools = demo_runs.link_only_ffmpeg(tmp_path / "only-ffmpeg", "fc-match")
    has_flite = (
        "flite"
        in subprocess.run(
            ["ffmpeg", "-hide_banner", "-filters"], capture_output=True, text=True, timeout=60
        ).stdout.split()
    )
    (tmp_path / "brand.toml").write_text("")
    out = tmp_path / "demo"
    done = subprocess.run(
        [sys.executable, str(MAKE_DEMO), str(out), "--brand", str(tmp_path / "brand.toml")],
        capture_output=True,
        text=True,
        cwd=tmp_path,
        env={**os.environ, "PATH": str(tools)},
        timeout=600,
        check=False,
    )
    assert done.returncode == 0, done.stdout + done.stderr
    voice = json.loads((out / "assets" / "manifest.json").read_text())["voice"]
    if has_flite:
        assert (voice["source"], voice["name"]) == ("default-tts", "flite:slt")
    else:
        assert voice["source"] == "none" and voice["reason"]


def test_a_missing_video_exits_2_even_where_ffmpeg_is_not_installed(tmp_path: Path) -> None:
    empty = tmp_path / "bin"
    empty.mkdir()
    done = run_media_check_raw(tmp_path / "nothing.mp4", env_path=str(empty))
    assert done.returncode == 2
    assert len(done.stderr.strip().splitlines()) == 1 and "does not exist" in done.stderr


def test_an_unreadable_video_carries_ffprobes_own_message(tmp_path: Path) -> None:
    require_ffmpeg()
    broken = tmp_path / "broken.mp4"
    broken.write_text("this is not a video")
    code, found = run_media_check(broken)
    assert code == 1
    assert "ffprobe exited" in found["container"][1], found["container"]


def test_make_demo_names_how_ffmpeg_finds_a_font_on_stderr_after_the_probe(tmp_path: Path) -> None:
    """With no font file for make_demo to name and no fc-match, ffmpeg's fontconfig picks one."""
    require_ffmpeg()
    (tmp_path / "brand.toml").write_text("")
    done = demo_runs.run_make_demo_naming_no_font(
        tmp_path, tmp_path / "demo", "--brand", tmp_path / "brand.toml"
    )
    assert done.returncode == 0, done.stdout + done.stderr
    assert demo_runs.NO_FC_MATCH_NOTE in done.stderr
    assert "font" not in done.stdout.replace("fontconfig", "")
