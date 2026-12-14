"""media_normalise.py: the one place that sets audio levels, tested on real ffmpeg output.

The step function and the pass limit run without ffmpeg; every other test measures what the script wrote
with media_check, the same way the check does.
"""

import json
import os
import signal
import subprocess
import sys
import time
from collections.abc import Callable
from pathlib import Path

import pytest
from test_media_check import (
    find_pids_by_cmdline,
    make_tone,
    make_video,
    require_ffmpeg,
    run_ffmpeg,
)

ROOT = Path(__file__).parents[1]
CHECKS = ROOT / "skills" / "review-loop" / "scripts" / "checks"
PEAKY_VOICE = Path(__file__).parent / "fakes" / "peaky_voice.py"
sys.path.insert(0, str(CHECKS))
import media_check  # noqa: E402 -- measures the written files as the real check does
import media_normalise as mn  # noqa: E402 -- the module under test

Levels = mn.Levels


def run_normalise(
    source: Path, target: Path, env_path: str | None = None
) -> subprocess.CompletedProcess[str]:
    env = None if env_path is None else {"PATH": env_path}
    return subprocess.run(
        [sys.executable, str(CHECKS / "media_normalise.py"), str(source), str(target)],
        capture_output=True,
        text=True,
        env=env,
        timeout=300,
        check=False,
    )


def assert_inside_the_bars(path: Path) -> None:
    lufs, peak = media_check.measure_loudness(path)
    assert abs(lufs - media_check.TARGET_LUFS) <= mn.LUFS_GOAL, f"{lufs} LUFS"
    assert peak <= mn.PEAK_GOAL, f"{peak} dBTP"


# ---- the step, without ffmpeg ---------------------------------------------------------------------


def test_a_pass_inside_the_goal_stops_the_loop() -> None:
    calls: list[Levels] = []

    def render(levels: Levels) -> mn.Measured:
        calls.append(levels)
        return (-16.2, -2.5)

    outcome = mn.reach_bars(render, Levels(3.0, -3.0))
    assert calls == [Levels(3.0, -3.0)]
    assert outcome.passes == 1 and outcome.measured == (-16.2, -2.5)


def test_a_quiet_pass_raises_the_gain_by_the_error() -> None:
    nxt = mn.choose_next_levels(Levels(0.0, -3.0), (-22.0, -8.0), None)
    assert nxt == Levels(6.0, -3.0)


def test_the_second_step_uses_the_slope_the_first_one_measured() -> None:
    # +10 dB of gain moved the loudness 4 LU (the limiter is working): 6 LU more needs 15 dB.
    nxt = mn.choose_next_levels(Levels(10.0, -3.0), (-20.0, -2.5), (Levels(0.0, -3.0), -24.0))
    assert nxt.gain == pytest.approx(10.0 + 4.0 / 0.4)


def test_the_slope_is_kept_between_a_fifth_and_one() -> None:
    flat = mn.choose_next_levels(Levels(10.0, -3.0), (-24.0, -2.5), (Levels(0.0, -3.0), -24.0))
    assert flat.gain == pytest.approx(10.0 + 8.0 / mn.MIN_SLOPE)
    steep = mn.choose_next_levels(Levels(10.0, -3.0), (-20.0, -2.5), (Levels(0.0, -3.0), -40.0))
    assert steep.gain == pytest.approx(10.0 + 4.0)


def test_a_peak_over_the_goal_lowers_the_ceiling_by_the_excess_and_a_margin() -> None:
    nxt = mn.choose_next_levels(Levels(4.0, -3.0), (-16.0, -1.0), None)
    assert nxt.ceiling == pytest.approx(-3.0 - (-1.0 - mn.PEAK_GOAL) - 0.2)
    assert mn.choose_next_levels(Levels(4.0, -3.0), (-16.0, -2.0), None).ceiling == -3.0


def test_the_loop_gives_up_after_eight_passes_naming_the_last_levels() -> None:
    calls: list[Levels] = []

    def render(levels: Levels) -> mn.Measured:
        calls.append(levels)
        return (-40.0 + len(calls), -2.0)

    with pytest.raises(mn.BarsNotReached) as raised:
        mn.reach_bars(render, Levels(0.0, -3.0))
    assert len(calls) == mn.MAX_PASSES == 8
    assert "-32.0 LUFS" in str(raised.value) and "-2.0 dBTP" in str(raised.value)


# ---- real audio ------------------------------------------------------------------------------------


@pytest.fixture(scope="module")
def sources(tmp_path_factory: pytest.TempPathFactory) -> dict[str, Path]:
    """Audio that today's fixed filter gets wrong in different ways, as WAV files."""
    require_ffmpeg()
    base = tmp_path_factory.mktemp("normalise")
    quiet = make_tone(base / "quiet.wav", -30.0)
    hot = base / "hot.wav"
    run_ffmpeg("-i", make_tone(base / "t.wav", -16.0), "-af", "volume=14dB", hot)
    pink = base / "pink.wav"
    run_ffmpeg(
        *("-f", "lavfi", "-i", "anoisesrc=d=6:c=pink:a=0.5", "-af", "volume=0.9,aresample=48000"),
        pink,
    )
    peaky = base / "peaky.wav"
    subprocess.run([sys.executable, str(PEAKY_VOICE), str(peaky), "x" * 80], check=True, timeout=60)
    return {"quiet": quiet, "hot": hot, "pink": pink, "peaky": peaky}


@pytest.mark.parametrize("kind", ["quiet", "hot", "pink", "peaky"])
@pytest.mark.parametrize("suffix", [".wav", ".mp4"])
def test_every_source_ends_inside_the_goal(
    sources: dict[str, Path], tmp_path: Path, kind: str, suffix: str
) -> None:
    source = sources[kind]
    if suffix == ".mp4":
        source = make_video(tmp_path / "in.mp4", source)
    target = tmp_path / f"out{suffix}"
    done = run_normalise(source, target)
    assert done.returncode == 0, done.stdout + done.stderr
    assert done.stdout.startswith("PASS normalise ") and len(done.stdout.splitlines()) == 1
    assert "dBTP" in done.stdout and "alimiter" in done.stdout
    assert_inside_the_bars(target)
    assert sorted(p.name for p in tmp_path.iterdir() if p.name.startswith(".normalise")) == []
    if suffix == ".mp4":
        info = media_check.probe(target)
        audio = media_check.list_streams(info, "audio")[0]
        assert audio["codec_name"] == "aac" and audio["sample_rate"] == "48000"
        assert media_check.list_streams(info, "video")[0]["codec_name"] == "h264"
        assert media_check.check_container(target, info).status == "PASS"
    else:
        audio = media_check.list_streams(media_check.probe(target), "audio")[0]
        assert audio["codec_name"] == "pcm_s16le" and audio["sample_rate"] == "48000"


def test_in_place_then_a_second_run_writes_nothing(
    sources: dict[str, Path], tmp_path: Path
) -> None:
    work = tmp_path / "work"
    work.mkdir()
    video = make_video(work / "demo.mp4", sources["hot"])
    first = run_normalise(video, video)
    assert first.returncode == 0, first.stdout + first.stderr
    assert_inside_the_bars(video)
    before, stamp = video.read_bytes(), video.stat().st_mtime_ns
    second = run_normalise(video, video)
    assert second.returncode == 0 and "nothing written" in second.stdout, second.stdout
    assert video.read_bytes() == before and video.stat().st_mtime_ns == stamp
    assert [p.name for p in work.iterdir()] == ["demo.mp4"]


def test_a_file_already_inside_the_goal_is_copied_to_a_different_target(
    sources: dict[str, Path], tmp_path: Path
) -> None:
    line = tmp_path / "line.wav"
    assert run_normalise(sources["quiet"], line).returncode == 0
    copy = tmp_path / "copy.wav"
    done = run_normalise(line, copy)
    assert done.returncode == 0 and "copied" in done.stdout, done.stdout
    assert copy.read_bytes() == line.read_bytes()


def test_audio_that_cannot_reach_the_bars_exits_1_and_leaves_everything_alone(
    tmp_path: Path,
) -> None:
    # One sample-wide click every 3 s: no gain makes it loud once it is limited below -1.8 dBTP.
    work = tmp_path / "work"
    work.mkdir()
    clicks = work / "clicks.wav"
    run_ffmpeg(
        *("-f", "lavfi", "-i", "aevalsrc='if(lt(mod(t,3),0.00003),0.9,0)':d=12:s=48000"), clicks
    )
    before = clicks.read_bytes()
    done = run_normalise(clicks, work / "out.wav")
    assert done.returncode == 1, done.stdout + done.stderr
    assert done.stdout.startswith("FAIL normalise ") and len(done.stdout.splitlines()) == 1
    assert "PASS" not in done.stdout and "Traceback" not in done.stderr
    assert clicks.read_bytes() == before
    assert [p.name for p in work.iterdir()] == ["clicks.wav"]


def test_unreachable_in_place_leaves_the_input_untouched(tmp_path: Path) -> None:
    work = tmp_path / "work"
    work.mkdir()
    clicks = work / "clicks.wav"
    run_ffmpeg(
        *("-f", "lavfi", "-i", "aevalsrc='if(lt(mod(t,3),0.00003),0.9,0)':d=12:s=48000"), clicks
    )
    before = clicks.read_bytes()
    assert run_normalise(clicks, clicks).returncode == 1
    assert clicks.read_bytes() == before and [p.name for p in work.iterdir()] == ["clicks.wav"]


@pytest.mark.parametrize(
    "case", ["missing", "not-media", "no-audio", "silent", "bad-suffix", "no-directory"]
)
def test_unusable_input_exits_2_with_one_line(
    sources: dict[str, Path], tmp_path: Path, case: str
) -> None:
    source, target = sources["pink"], tmp_path / "out.wav"
    if case == "missing":
        source = tmp_path / "nothing.wav"
    elif case == "not-media":
        source = tmp_path / "text.wav"
        source.write_text("this is not audio")
    elif case == "no-audio":
        source = tmp_path / "picture.mp4"
        run_ffmpeg(
            *("-f", "lavfi", "-i", "color=c=black:s=64x64:d=1"), "-pix_fmt", "yuv420p", source
        )
    elif case == "silent":
        source = tmp_path / "silence.wav"
        run_ffmpeg(*("-f", "lavfi", "-i", "anullsrc=r=48000:cl=mono", "-t", "2"), source)
    elif case == "bad-suffix":
        target = tmp_path / "out.flac"
    else:
        target = tmp_path / "missing-dir" / "out.wav"
    done = run_normalise(source, target)
    assert done.returncode == 2, done.stdout + done.stderr
    assert len(done.stderr.strip().splitlines()) == 1, done.stderr
    assert "Traceback" not in done.stderr and "PASS" not in done.stdout
    assert not target.exists()


def test_without_ffmpeg_it_exits_127_and_says_not_run(
    sources: dict[str, Path], tmp_path: Path
) -> None:
    empty = tmp_path / "bin"
    empty.mkdir()
    done = run_normalise(sources["pink"], tmp_path / "out.wav", env_path=str(empty))
    assert done.returncode == 127
    assert done.stdout.startswith("SKIP normalise not run:") and "PASS" not in done.stdout
    assert not (tmp_path / "out.wav").exists()


def test_a_path_with_a_space_a_quote_and_a_command_substitution_stays_literal(
    sources: dict[str, Path], tmp_path: Path
) -> None:
    folder = tmp_path / "it's a $(touch pwned) folder"
    folder.mkdir()
    source, target = folder / "in $(touch pwned).wav", folder / "out 'x' `touch pwned`.wav"
    source.write_bytes(sources["quiet"].read_bytes())
    done = run_normalise(source, target)
    assert done.returncode == 0, done.stdout + done.stderr
    assert_inside_the_bars(target)
    assert not [p for p in (tmp_path, folder, Path.cwd()) if (p / "pwned").exists()]
    assert os.listdir(folder).count("pwned") == 0


# ---- the streams a video carries ------------------------------------------------------------------

CHAPTERS = """;FFMETADATA1
title=Demo title
[CHAPTER]
TIMEBASE=1/1000
START=0
END=3000
title=Intro
[CHAPTER]
TIMEBASE=1/1000
START=3000
END=6000
title=Outro
"""


def make_video_with_extras(base: Path) -> Path:
    """A quiet 6 s video with two caption tracks (eng, spa), two chapters, a title tag and a timecode."""
    (base / "en.srt").write_text("1\n00:00:01,000 --> 00:00:03,000\nHello captions\n")
    (base / "es.srt").write_text("1\n00:00:01,000 --> 00:00:03,000\nHola subtitulos\n")
    (base / "chapters.txt").write_text(CHAPTERS)
    plain = make_video(base / "plain.mp4", make_tone(base / "quiet.wav", -30.0))
    path = base / "extras.mp4"
    run_ffmpeg(
        *("-i", plain, "-i", base / "en.srt", "-i", base / "es.srt", "-i", base / "chapters.txt"),
        *("-map", "0:v", "-map", "0:a", "-map", "1", "-map", "2", "-map_metadata", "3"),
        *("-map_chapters", "3", "-c:v", "copy", "-c:a", "copy", "-c:s", "mov_text"),
        *("-metadata:s:s:0", "language=eng", "-metadata:s:s:1", "language=spa"),
        *("-timecode", "01:00:00:00", "-write_tmcd", "on", "-movflags", "+faststart", path),
    )
    return path


def describe_streams(path: Path) -> dict[str, object]:
    """What a rewrite must keep: stream kinds, languages, tags, chapters, timecode and caption text."""
    info = media_check.probe(path)
    streams = info["streams"]
    captions = []
    for number in range(len(media_check.list_streams(info, "subtitle"))):
        done = subprocess.run(
            ["ffmpeg", "-v", "error", "-i", str(path), "-map", f"0:s:{number}", "-f", "srt", "-"],
            capture_output=True,
            text=True,
            timeout=60,
            check=True,
        )
        captions.append(done.stdout)
    chapters = subprocess.run(
        ["ffprobe", "-v", "error", "-show_chapters", "-print_format", "json", str(path)],
        capture_output=True,
        text=True,
        timeout=60,
        check=True,
    ).stdout
    return {
        "kinds": [(s["codec_type"], s["codec_name"]) for s in streams if s["codec_type"] != "data"],
        "data_tags": [s["codec_tag_string"] for s in streams if s["codec_type"] == "data"],
        "languages": [s.get("tags", {}).get("language") for s in streams],
        "timecodes": [
            s["tags"].get("timecode") for s in streams if "timecode" in s.get("tags", {})
        ],
        "title": info["format"]["tags"]["title"],
        "chapters": [c["tags"]["title"] for c in json.loads(chapters)["chapters"]],
        "captions": captions,
        "count": len(streams),
    }


def test_normalising_a_video_in_place_keeps_captions_chapters_and_tags(tmp_path: Path) -> None:
    require_ffmpeg()
    video = make_video_with_extras(tmp_path)
    before = describe_streams(video)
    assert before["data_tags"] == ["text", "tmcd"] and before["timecodes"]
    done = run_normalise(video, video)
    assert done.returncode == 0, done.stdout + done.stderr
    assert_inside_the_bars(video)
    assert describe_streams(video) == before
    # Lower the level and normalise again: the count of streams stays the same.
    lowered = tmp_path / "lowered.mp4"
    run_ffmpeg(
        *(
            "-i",
            video,
            *media_check.KEEP_STREAMS,
            "-c",
            "copy",
            "-c:a",
            "aac",
            "-af",
            "volume=-12dB",
        ),
        lowered,
    )
    assert describe_streams(lowered)["count"] == before["count"]
    again = run_normalise(lowered, lowered)
    assert again.returncode == 0, again.stdout + again.stderr
    assert_inside_the_bars(lowered)
    assert describe_streams(lowered) == before


def test_a_video_with_two_audio_tracks_is_refused_and_left_alone(tmp_path: Path) -> None:
    require_ffmpeg()
    video = make_video(tmp_path / "two.mp4", make_tone(tmp_path / "a.wav", -30.0))
    second = make_tone(tmp_path / "b.wav", -30.0)
    two = tmp_path / "in.mp4"
    run_ffmpeg(
        "-i", video, "-i", second, *("-map", "0", "-map", "1:a", "-c", "copy", "-c:a:1", "aac"), two
    )
    before = two.read_bytes()
    done = run_normalise(two, two)
    assert done.returncode == 2, done.stdout + done.stderr
    assert len(done.stderr.strip().splitlines()) == 1 and "2 audio streams" in done.stderr
    assert two.read_bytes() == before
    assert sorted(p.name for p in tmp_path.iterdir() if p.name.startswith(".")) == []
    assert not (tmp_path / "out.mp4").exists()


def test_a_track_it_does_not_carry_is_refused_and_nothing_is_written(tmp_path: Path) -> None:
    require_ffmpeg()
    video = make_video(tmp_path / "plain.mp4", make_tone(tmp_path / "a.wav", -30.0))
    (tmp_path / "notes.bin").write_bytes(b"notes")
    source, target = tmp_path / "in.mkv", tmp_path / "out.mp4"
    run_ffmpeg(
        *("-i", video, "-attach", tmp_path / "notes.bin"),
        *("-metadata:s:t", "mimetype=application/octet-stream", "-c", "copy", source),
    )
    done = run_normalise(source, target)
    assert done.returncode == 2, done.stdout + done.stderr
    assert len(done.stderr.strip().splitlines()) == 1 and "attachment" in done.stderr
    assert not target.exists()
    assert sorted(p.name for p in tmp_path.iterdir() if p.name.startswith(".")) == []


def test_only_chapter_and_timecode_data_tracks_count_as_carried() -> None:
    carried = [
        {"index": 0, "codec_type": "video", "codec_tag_string": "avc1"},
        {"index": 1, "codec_type": "audio", "codec_tag_string": "mp4a"},
        {"index": 2, "codec_type": "subtitle", "codec_tag_string": "tx3g"},
        {"index": 3, "codec_type": "data", "codec_tag_string": "text"},
        {"index": 4, "codec_type": "data", "codec_tag_string": "tmcd"},
    ]
    assert mn.list_uncarried_streams({"streams": carried}) == []
    lost = [
        {"index": 5, "codec_type": "data", "codec_tag_string": "gpmd"},
        {"index": 6, "codec_type": "attachment", "codec_tag_string": "[0][0][0][0]"},
    ]
    assert mn.list_uncarried_streams({"streams": carried + lost}) == [
        "stream 5 (data, gpmd)",
        "stream 6 (attachment, [0][0][0][0])",
    ]


def wait_until(condition: Callable[[], object], seconds: float) -> object:
    """Poll `condition` every 10 ms for `seconds`; return its last value."""
    deadline = time.monotonic() + seconds
    while True:
        value = condition()
        if value or time.monotonic() > deadline:
            return value
        time.sleep(0.01)


def test_a_signal_during_a_render_kills_ffmpeg_and_leaves_no_scratch_file(tmp_path: Path) -> None:
    require_ffmpeg()
    # Quiet and long, so the first pass cannot be the last and each render and measurement takes a while.
    source = make_tone(tmp_path / "quiet.wav", -30.0, seconds=120)
    target = tmp_path / "out" / "result.wav"
    target.parent.mkdir()
    script = subprocess.Popen(
        [sys.executable, str(CHECKS / "media_normalise.py"), str(source), str(target)],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    try:
        scratch_text = str(target.parent / ".normalise-")
        children = wait_until(lambda: find_pids_by_cmdline(scratch_text), 30)
        assert children, "no ffmpeg ever worked on a .normalise- scratch file"
        script.send_signal(signal.SIGTERM)
        assert script.wait(timeout=30) == 128 + signal.SIGTERM
    finally:
        if script.poll() is None:
            script.kill()
            script.wait()
        script.communicate()
    assert wait_until(lambda: not find_pids_by_cmdline(scratch_text), 5), "ffmpeg is still running"
    assert list(target.parent.iterdir()) == []
