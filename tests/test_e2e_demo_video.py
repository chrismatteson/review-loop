"""bench/e2e_demo_video.py without any model call: the dry run builds the repo the live run would use."""

import importlib.util
import json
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
