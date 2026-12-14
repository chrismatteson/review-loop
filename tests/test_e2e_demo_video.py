"""bench/e2e_demo_video.py without any model call: the dry run builds the repo the live run would use."""

import importlib.util
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

BENCH = Path(__file__).parents[1] / "bench"
LAUNCHER = Path(__file__).parents[1] / "skills" / "review-loop" / "scripts" / "review-loop.py"


@pytest.fixture(scope="module")
def e2e():
    sys.path.insert(0, str(BENCH))
    spec = importlib.util.spec_from_file_location(
        "bench_e2e_demo_video", BENCH / "e2e_demo_video.py"
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def build_dry_run_repo(e2e, tmp_path, monkeypatch):
    """Run the dry run with the repo kept (the script deletes its own temp dir), return the repo."""
    kept = tmp_path / "work" / "repo"
    real = e2e.tempfile.TemporaryDirectory

    class Keep:
        def __init__(self, prefix):
            (tmp_path / "work").mkdir()

        def __enter__(self):
            return str(tmp_path / "work")

        def __exit__(self, *exc):
            return False

    monkeypatch.setattr(e2e.tempfile, "TemporaryDirectory", Keep)
    monkeypatch.delenv("CLAUDE_CODE_OAUTH_TOKEN", raising=False)
    try:
        assert e2e.main(["--out", str(tmp_path / "out"), "--dry-run"]) == 0
    finally:
        monkeypatch.setattr(e2e.tempfile, "TemporaryDirectory", real)
    return kept


def test_dry_run_builds_a_repo_the_packs_apply_to(e2e, tmp_path, monkeypatch):
    repo = build_dry_run_repo(e2e, tmp_path, monkeypatch)
    standards = subprocess.run(
        [sys.executable, str(LAUNCHER), "standards"],
        cwd=repo,
        text=True,
        capture_output=True,
        check=True,
    ).stdout
    for prefix in ("BR-", "DEMO-", "MEDIA-"):
        assert prefix in standards
    # The tool's own test passes, and the repo has no brand or voice configuration.
    subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider"],
        cwd=repo,
        check=True,
        capture_output=True,
    )
    assert not list(repo.rglob("brand.toml"))
    assert "voice" not in (repo / ".review-loop" / "config.toml").read_text()
    assert (tmp_path / "out" / "review-loop-config" / "CRITERIA.md").is_file()


def test_the_tool_names_the_changed_column(e2e, tmp_path, monkeypatch):
    repo = build_dry_run_repo(e2e, tmp_path, monkeypatch)
    result = subprocess.run(
        [sys.executable, "schemacheck.py", "data/orders_renamed.csv", "data/orders.contract.json"],
        cwd=repo,
        text=True,
        capture_output=True,
    )
    assert result.returncode == 1 and "customer_id" in result.stdout


def test_the_prompt_carries_no_rule_text(e2e):
    for word in ("MEDIA-", "DEMO-", "LUFS", "media_check", "manifest"):
        assert word not in e2e.AUTHOR_PROMPT


def test_check_final_round_passed_reads_the_ledger(e2e):
    blocked = {"kind": "round", "score": 2}
    passed = {"kind": "round", "score": 0}
    assert e2e.check_final_round_passed([blocked, passed])
    assert not e2e.check_final_round_passed([passed, blocked])
    assert not e2e.check_final_round_passed([passed, {"kind": "escalation"}])
    assert not e2e.check_final_round_passed([])


def test_credential_scan_finds_secrets_in_copied_text(e2e, tmp_path):
    (tmp_path / "ok.txt").write_text("nothing here\n")
    (tmp_path / "leak.txt").write_text("auth sk-ant-oat01-abcdefghijkl\nand hunter2-value\n")
    hits = e2e.scan_copied_text(tmp_path, ["hunter2-value"])
    assert len(hits) == 2 and all(h.startswith("leak.txt") for h in hits)
    assert json.dumps(hits).count("ok.txt") == 0


def make_fake_package(e2e, repo, listed_extra=()):
    """Write a tiny demo package (a real 1 s video, a slide, a voiceover line) and its manifest."""
    assert shutil.which("ffmpeg"), "ffmpeg must be on PATH"
    package = repo / e2e.DEMO_DIR
    (package / "assets" / "slides").mkdir(parents=True)
    (package / "assets" / "audio").mkdir()
    ffmpeg = ["ffmpeg", "-y", "-v", "error", "-f", "lavfi"]
    colour = ["-i", "color=s=320x240:d=1"]
    subprocess.run(
        [*ffmpeg, *colour, "-frames:v", "1", str(package / "assets/slides/01.png")], check=True
    )
    subprocess.run([*ffmpeg, "-i", "sine=d=1", str(package / "assets/audio/01.wav")], check=True)
    subprocess.run(
        [*ffmpeg, *colour, "-f", "lavfi", "-i", "sine=d=1", "-c:v", "libx264", "-pix_fmt", "yuv420p",
         "-c:a", "aac", str(repo / e2e.VIDEO)],
        check=True,
    )  # fmt: skip
    sections: list[dict[str, str | None]] = [
        {"slide": "assets/slides/01.png", "voiceover": "assets/audio/01.wav"}
    ]
    sections += [{"slide": name, "voiceover": None} for name in listed_extra]
    (repo / e2e.MANIFEST).write_text(
        json.dumps({"voice": {"source": "none", "reason": "test"}, "sections": sections})
    )
    (package / "README.md").write_text("readme")


def test_collect_evidence_copies_every_file_the_manifest_lists_in_the_package_layout(e2e, tmp_path):
    repo, out = tmp_path / "repo", tmp_path / "out"
    out.mkdir()
    make_fake_package(e2e, repo)
    summary = e2e.collect_evidence(repo, out, dict(os.environ))
    copy = out / e2e.PACKAGE_COPY
    for relative in (
        "schema-guard.mp4",
        "assets/manifest.json",
        "assets/slides/01.png",
        "assets/audio/01.wav",
    ):
        assert (copy / relative).is_file(), relative
    assert summary["video_copied"] is True
    # media_check ran on the copy, with the copied manifest: its `manifest` line resolves the copied paths.
    report = (out / "media_check_committed.txt").read_text()
    assert "PASS manifest" in report, report
    assert summary["media_check_committed_exit"] in (0, 1)


def test_collect_evidence_fails_when_a_listed_file_is_missing(e2e, tmp_path):
    repo, out = tmp_path / "repo", tmp_path / "out"
    out.mkdir()
    make_fake_package(e2e, repo, listed_extra=["assets/slides/gone.png"])
    summary = e2e.collect_evidence(repo, out, dict(os.environ))
    assert summary["media_check_committed_exit"] != 0
    report = (out / "media_check_committed.txt").read_text()
    assert "assets/slides/gone.png is listed but does not exist" in report, report
    assert (out / e2e.PACKAGE_COPY / "assets/slides/01.png").is_file()


def test_collect_evidence_fails_when_the_video_is_over_the_copy_cap(e2e, tmp_path, monkeypatch):
    repo, out = tmp_path / "repo", tmp_path / "out"
    out.mkdir()
    make_fake_package(e2e, repo)
    monkeypatch.setattr(e2e, "MAX_VIDEO_COPY_BYTES", 10)
    summary = e2e.collect_evidence(repo, out, dict(os.environ))
    assert summary["media_check_committed_exit"] != 0 and summary["video_copied"] is False
    assert "copy cap" in (out / "media_check_committed.txt").read_text()


def test_collect_evidence_refuses_a_listed_path_outside_the_package(e2e, tmp_path):
    repo, out = tmp_path / "repo", tmp_path / "out"
    out.mkdir()
    make_fake_package(e2e, repo, listed_extra=["../../outside.png"])
    (repo / "outside.png").write_bytes(b"x")
    summary = e2e.collect_evidence(repo, out, dict(os.environ))
    assert summary["media_check_committed_exit"] != 0
    assert "outside" in (out / "media_check_committed.txt").read_text()
    assert not (out / "outside.png").exists()


@pytest.mark.parametrize("text", ["[]", "null", '"x"', "3", "{nope", "[" * 200_000])
def test_collect_evidence_records_a_manifest_media_check_refuses(e2e, tmp_path, text):
    repo, out = tmp_path / "repo", tmp_path / "out"
    out.mkdir()
    make_fake_package(e2e, repo)
    (repo / e2e.MANIFEST).write_text(text)
    summary = e2e.collect_evidence(repo, out, dict(os.environ))
    assert summary["media_check_exit"] == 2
    assert summary["media_check_committed_exit"] != 0
    report = (out / "media_check_committed.txt").read_text()
    assert f"copy problem: cannot read the manifest {e2e.MANIFEST}" in report, report
    assert summary["video_copied"] is True
    assert (out / e2e.PACKAGE_COPY / "assets/manifest.json").is_file()


@pytest.mark.parametrize("kind", ["link-to-itself", "long-name", "nul-byte", "directory"])
def test_collect_evidence_records_a_listed_file_it_cannot_copy(e2e, tmp_path, kind):
    repo, out = tmp_path / "repo", tmp_path / "out"
    out.mkdir()
    name = {
        "link-to-itself": "assets/slides/loop.png",
        "long-name": "assets/slides/" + "x" * 5_000 + ".png",
        "nul-byte": "assets/slides/a\0b.png",
        "directory": "assets/slides",
    }[kind]
    make_fake_package(e2e, repo, listed_extra=[name])
    if kind == "link-to-itself":
        (repo / e2e.DEMO_DIR / name).symlink_to("loop.png")
    summary = e2e.collect_evidence(repo, out, dict(os.environ))
    assert summary["media_check_committed_exit"] != 0
    report = (out / "media_check_committed.txt").read_text()
    assert f"copy problem: {name} " in report, report
    assert (out / e2e.PACKAGE_COPY / "assets/slides/01.png").is_file()
