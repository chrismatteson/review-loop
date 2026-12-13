"""Shared fixtures: an isolated environment, fake engines first on PATH, and a real git repo to review."""

import json
import os
import shutil
import subprocess
from pathlib import Path
from typing import Any

import pytest

FAKES = Path(__file__).parent / "fakes"
# The fake engine is one script that acts as whichever engine its own name says, so each engine's
# name is a link to it rather than a copy.
ENGINE_NAMES = ("claude", "codex", "agy")
PASS_REPLY = "BLOCKING: 0\nVERDICT: PASS\n"
BLOCK_REPLY = (
    "FINDING: crash on empty input\n"
    'Breaks: acceptance: "handles empty input"\n'
    "Evidence: command: python src/app.py '' | output: Traceback (most recent call last)\n\n"
    "BLOCKING: 1\nVERDICT: FAIL\n"
)


def load_existing_task(root: Path) -> dict[str, Any]:
    """`state.load_task` for a repo that must have a task: a missing one fails the test here."""
    from review_loop import state

    task = state.load_task(root)
    assert task is not None, f"no review-loop task under {root}"
    return task


def make_engine_bin(bin_dir: Path, names: tuple[str, ...]) -> None:
    """Create `bin_dir` holding a link to the fake engine under each of `names`."""
    shutil.rmtree(bin_dir, ignore_errors=True)
    bin_dir.mkdir()
    for name in names:
        (bin_dir / name).symlink_to(FAKES / "engine.py")


class Harness:
    """A temp git repo with a pinned-able task, plus controls for the fake engines."""

    def __init__(self, root: Path, tmp: Path) -> None:
        self.root = root
        self.tmp = tmp
        self.replies = tmp / "replies"
        self.replies.mkdir()
        self.log = tmp / "calls.jsonl"

    def run_git(self, *args: str) -> str:
        out = subprocess.run(
            ["git", "-C", str(self.root), *args], check=True, capture_output=True, text=True
        )
        return out.stdout

    def write(self, rel: str, text: str) -> Path:
        path = self.root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        return path

    def commit(self, message: str = "change") -> None:
        self.run_git("add", "-A")
        self.run_git("commit", "-q", "-m", message)

    def write_config(self, toml: str) -> None:
        if "[standards]" not in toml:
            toml += "\n[standards]\nextend = false\n"
        self.write(".review-loop/config.toml", toml)

    def reply(self, judge: str, text: str) -> None:
        (self.replies / f"{judge}.txt").write_text(text, encoding="utf-8")

    def reply_all(self, text: str) -> None:
        for judge in ("completeness", "correctness", "craft"):
            self.reply(judge, text)

    def read_calls(self) -> list[dict[str, Any]]:
        if not self.log.is_file():
            return []
        return [json.loads(line) for line in self.log.read_text().splitlines()]

    def pin(self) -> dict[str, Any]:
        from review_loop import loop

        return loop.pin_task(self.root)

    def review(self, host: str = "claude", **kwargs):
        from review_loop import loop

        return loop.run_review(self.root, host, **kwargs)


@pytest.fixture(autouse=True)
def isolated_env(tmp_path, monkeypatch):
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(home / "config"))
    monkeypatch.setenv("XDG_STATE_HOME", str(home / "state"))
    monkeypatch.setenv("REVIEW_LOOP_STATE_DIR", str(tmp_path / "state"))
    make_engine_bin(tmp_path / "engine-bin", ENGINE_NAMES)
    monkeypatch.setenv("PATH", f"{tmp_path / 'engine-bin'}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setenv("FAKE_LOG", str(tmp_path / "calls.jsonl"))
    monkeypatch.setenv("FAKE_REPLY_DIR", str(tmp_path / "replies"))
    for name in ("REVIEW_LOOP_REVIEWER", "FAKE_MODE", "FAKE_CODEX_LOGIN_EXIT"):
        monkeypatch.delenv(name, raising=False)
    for judge in ("COMPLETENESS", "CORRECTNESS", "CRAFT"):
        monkeypatch.delenv(f"FAKE_MODE_{judge}", raising=False)
        monkeypatch.delenv(f"FAKE_WRITE_{judge}", raising=False)
    for name, value in (
        ("GIT_AUTHOR_NAME", "t"),
        ("GIT_AUTHOR_EMAIL", "t@e"),
        ("GIT_COMMITTER_NAME", "t"),
        ("GIT_COMMITTER_EMAIL", "t@e"),
    ):
        monkeypatch.setenv(name, value)


@pytest.fixture
def h(tmp_path):
    root = tmp_path / "repo"
    root.mkdir()
    harness = Harness(root, tmp_path)
    subprocess.run(["git", "-C", str(root), "init", "-q", "-b", "main"], check=True)
    harness.write("src/app.py", "def run(x):\n    return x\n")
    harness.write(
        "tests/test_app.py",
        "from src.app import run\n\n\ndef test_one():\n    assert run(1) == 1\n"
        "\n\ndef test_two():\n    assert run(2) == 2\n",
    )
    harness.commit("initial")
    harness.write(".review-loop/CRITERIA.md", "# Done\n\n- handles empty input\n")
    harness.write_config("[standards]\nextend = false\n")
    return harness


@pytest.fixture
def only(tmp_path, monkeypatch):
    """Put only the named fake engines (and git) on PATH."""

    def install(*names):
        bin_dir = tmp_path / "bin"
        make_engine_bin(bin_dir, names)
        # The fakes are `#!/usr/bin/env python3` scripts, so python and git must stay reachable.
        git, python3 = shutil.which("git"), shutil.which("python3")
        assert git and python3, "the fakes need git and python3 on PATH"
        tools = {Path(git).parent, Path(python3).parent}
        monkeypatch.setenv("PATH", os.pathsep.join([str(bin_dir), *map(str, tools)]))

    return install
