"""Judge progress: per-judge states in progress.json, the heartbeat, `status` and the live stderr lines."""

import json
import os
import subprocess
import sys
import threading
import time
from datetime import UTC, datetime, timedelta

import pytest
from conftest import BLOCK_REPLY, PASS_REPLY, load_existing_task
from review_loop import hooks, loop, progress, state
from review_loop.cli import main

JUDGES = ("completeness", "correctness", "craft")
# A custom reviewer engine: sleeps argv[2] seconds, then passes. The judge named in argv[3] first
# gives a reply with no verdict, and passes when asked again. argv[1] is a dir counting each judge's asks.
ENGINE = """\
import pathlib, re, sys, time
judge = re.search(r"You are the \\*\\*(\\w+)\\*\\* reviewer", sys.stdin.read()).group(1)
asks = pathlib.Path(sys.argv[1]) / judge
before = len(asks.read_text()) if asks.exists() else 0
asks.write_text("x" * (before + 1))
time.sleep(float(sys.argv[2]))
print("I looked and have thoughts." if judge == sys.argv[3] and not before else "BLOCKING: 0\\nVERDICT: PASS")
"""


def use_engine(h, tmp_path, *, sleep=0.0, unusable_first="", extra=""):
    script = tmp_path / "engine.py"
    script.write_text(ENGINE, encoding="utf-8")
    asks = tmp_path / "asks"
    asks.mkdir()
    command = [sys.executable, str(script), str(asks), str(sleep), unusable_first]
    h.write_config(f"[reviewer]\ncommand = {json.dumps(command)}\n{extra}")


def read_progress(h):
    return json.loads((state.locate_state_dir(h.root) / progress.PROGRESS_FILE).read_text())


def list_heartbeat_threads():
    return [t for t in threading.enumerate() if t.name == "review-loop-heartbeat"]


def format_timestamp_ago(seconds):
    return (datetime.now(UTC) - timedelta(seconds=seconds)).strftime("%Y-%m-%dT%H:%M:%SZ")


def build_judge_entry(state_="done", **fields):
    entry = {
        "state": state_,
        "attempt": 1,
        "retries": 0,
        "retry_reason": "",
        "started": format_timestamp_ago(30),
        "finished": "" if state_ in ("running", "retrying") else format_timestamp_ago(5),
        "reason": "",
    }
    return {**entry, **fields}


def write_progress(h, **fields):
    review = {
        "state": "running",
        "round": 2,
        "max_rounds": 8,
        "engine": "codex",
        "pid": os.getpid(),
        "started": format_timestamp_ago(60),
        "heartbeat": format_timestamp_ago(1),
        "finished": "",
        "judges": {j: build_judge_entry("running") for j in JUDGES},
    }
    path = state.locate_state_dir(h.root) / progress.PROGRESS_FILE
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({**review, **fields}), encoding="utf-8")
    return path


def run_status(h, capsys):
    code = main(["status", "--repo", str(h.root)])
    out = capsys.readouterr().out
    return code, out


# --- what a review writes ---


def test_a_passing_review_leaves_every_judge_done(h):
    h.pin()
    outcome = h.review()
    assert (outcome.kind, outcome.round) == (loop.PASS, 1)
    review = read_progress(h)
    assert (review["state"], review["round"], review["max_rounds"]) == ("finished", 1, 8)
    assert review["engine"] == "codex" and review["pid"] == os.getpid()
    assert review["finished"] and review["heartbeat"] and review["started"]
    assert list(review["judges"]) == list(JUDGES)
    for entry in review["judges"].values():
        assert (entry["state"], entry["attempt"], entry["retries"]) == ("done", 1, 0)
        assert entry["started"] and entry["finished"] and entry["reason"] == ""


def test_the_round_is_the_one_being_reviewed(h):
    h.pin()
    h.reply("correctness", BLOCK_REPLY)
    assert h.review().kind == loop.BLOCK
    h.reply_all(PASS_REPLY)
    h.write("src/app.py", "def run(x):\n    return 2\n")
    assert h.review().round == 2
    assert read_progress(h)["round"] == load_existing_task(h.root)["round"] == 2


def test_an_unusable_then_usable_reply_is_one_recorded_retry(h, tmp_path):
    use_engine(h, tmp_path, unusable_first="correctness")
    h.pin()
    assert h.review().kind == loop.PASS
    judges = read_progress(h)["judges"]
    assert judges["correctness"] == {
        **judges["correctness"],
        "state": "done",
        "attempt": 2,
        "retries": 1,
        "retry_reason": "unusable reply",
    }
    assert (judges["craft"]["retries"], judges["craft"]["retry_reason"]) == (0, "")


def test_an_engine_that_times_out_is_evicted(h, monkeypatch):
    h.write_config("[reviewer]\ntimeout = 1\n")
    h.pin()
    monkeypatch.setenv("FAKE_MODE_CORRECTNESS", "hang")
    assert h.review().undecided
    judges = read_progress(h)["judges"]
    assert judges["correctness"] == {
        **judges["correctness"],
        "state": "evicted",
        "reason": "timeout",
        "attempt": 2,
        "retries": 1,
        "retry_reason": "timeout",
    }
    assert judges["craft"]["state"] == "done"


def test_an_engine_error_fails_the_judge(h, monkeypatch):
    h.pin()
    monkeypatch.setenv("FAKE_MODE_CRAFT", "crash")
    h.review()
    craft = read_progress(h)["judges"]["craft"]
    assert (craft["state"], craft["reason"], craft["retry_reason"]) == (
        "failed",
        "engine error",
        "engine error",
    )


def test_the_deadline_evicts_every_unfinished_judge(h, monkeypatch):
    # 4s: enough to clone three snapshots and start the judges, which then hang past it.
    h.write_config("[review]\ndeadline = 4\n")
    h.pin()
    monkeypatch.setenv("FAKE_MODE", "hang")
    outcome = h.review()
    assert outcome.undecided and "deadline" in outcome.reason
    review = read_progress(h)
    assert review["state"] == "finished"
    assert {j: (e["state"], e["reason"]) for j, e in review["judges"].items()} == {
        j: ("evicted", "deadline") for j in JUDGES
    }
    assert list_heartbeat_threads() == []


def test_the_heartbeat_advances_during_a_slow_review_and_stops_after(h, tmp_path, monkeypatch):
    monkeypatch.setattr(progress, "HEARTBEAT_INTERVAL", 0.05)
    use_engine(h, tmp_path, sleep=2.5)
    h.pin()
    outcomes = []
    review = threading.Thread(target=lambda: outcomes.append(h.review()))
    review.start()
    beats = set()
    while review.is_alive():
        try:
            seen = read_progress(h)
        except (OSError, ValueError):
            seen = {}  # not written yet
        if seen.get("state") == "running":
            beats.add(seen["heartbeat"])
        time.sleep(0.05)
    review.join()
    assert outcomes[0].kind == loop.PASS
    assert len(beats) >= 2, beats  # timestamps are to the second; the judges took 2.5s
    assert list_heartbeat_threads() == []


def test_a_progress_file_that_cannot_be_written_does_not_change_the_review(h, capsys):
    h.pin()
    # os.replace onto a directory fails with an OSError on every write.
    (state.locate_state_dir(h.root) / progress.PROGRESS_FILE).mkdir(parents=True)
    outcome = h.review()
    assert (outcome.kind, outcome.round) == (loop.PASS, 1)
    task = load_existing_task(h.root)
    assert (task["status"], task["round"]) == ("passed", 1)
    assert capsys.readouterr().err.count("could not write review progress") == 1
    assert list_heartbeat_threads() == []


def test_progress_holds_no_prompt_reply_or_finding_text(h, monkeypatch):
    h.pin()
    h.reply(
        "correctness",
        'FINDING: zebra-title-marker\nBreaks: acceptance: "handles empty input"\n'
        "Evidence: command: python src/app.py '' | output: zebra-evidence-marker\n\n"
        "BLOCKING: 1\nVERDICT: FAIL\n",
    )
    monkeypatch.setenv("FAKE_MODE_CRAFT", "crash")
    h.review()
    text = (state.locate_state_dir(h.root) / progress.PROGRESS_FILE).read_text()
    assert [c for c in h.read_calls() if c["judge"] == "correctness"], "the judge ran"
    for leaked in ("zebra", "VERDICT", "handles empty input", "fake engine crashed", "You are the"):
        assert leaked not in text


# --- `status` ---


def test_status_shows_one_line_per_judge_after_a_review(h, capsys):
    h.pin()
    h.review()
    code, out = run_status(h, capsys)
    assert code == 0
    assert "review: round 1 of 8, engine codex" in out and ", finished " in out
    for judge in JUDGES:
        [line] = [line for line in out.splitlines() if line.strip().startswith(judge)]
        assert "done" in line and "attempt 1, retries 0" in line


def test_status_shows_a_running_review_with_reasons(h, capsys):
    h.pin()
    judges = {
        "completeness": build_judge_entry("running"),
        "correctness": build_judge_entry("retrying", attempt=2, retries=1, retry_reason="timeout"),
        "craft": build_judge_entry("evicted", reason="timeout\x1b[2J"),
    }
    write_progress(h, judges=judges)
    code, out = run_status(h, capsys)
    assert code == 0 and "running (heartbeat" in out and f"pid {os.getpid()}" in out
    assert "attempt 2, retries 1" in out and "retried: timeout" in out
    assert "(timeout?[2J)" in out and "\x1b" not in out  # no terminal control from the file


def test_status_calls_a_review_with_an_old_heartbeat_stale(h, capsys, monkeypatch):
    # The clock is frozen: with two readings of the real one, a second boundary between them made the age
    # 10m01s and failed the exact text below now and then.
    read_at = datetime.now(UTC).replace(microsecond=0)

    class FrozenDatetime(datetime):
        @classmethod
        def now(cls, tz=None):
            return read_at

    monkeypatch.setattr(progress, "datetime", FrozenDatetime)
    h.pin()
    heartbeat = (read_at - timedelta(seconds=600)).strftime("%Y-%m-%dT%H:%M:%SZ")
    write_progress(h, heartbeat=heartbeat)
    _, out = run_status(h, capsys)
    assert "appears to have died (stale: no heartbeat for 10m00s)" in out
    assert "running (heartbeat" not in out


def test_status_calls_a_review_whose_process_is_gone_stale(h, capsys):
    h.pin()
    gone = subprocess.Popen(["true"])
    gone.wait()
    write_progress(h, pid=gone.pid)
    _, out = run_status(h, capsys)
    assert f"appears to have died (stale: process {gone.pid} is not running)" in out


@pytest.mark.parametrize(
    "corrupt",
    [
        lambda good: b"{",
        lambda good: b"[]",
        lambda good: b"\xff",
        lambda good: {"state": "running"},
        lambda good: {**good, "state": "paused"},
        lambda good: {**good, "pid": 0},
        lambda good: {**good, "pid": True},
        lambda good: {**good, "heartbeat": "yesterday"},
        lambda good: {**good, "judges": {"craft": build_judge_entry("asleep")}},
        lambda good: {**good, "judges": {"craft": {"state": "done"}}},
        lambda good: {**good, "judges": ["craft"]},
    ],
)
def test_status_says_a_malformed_progress_file_is_unreadable(h, capsys, corrupt):
    h.pin()
    path = write_progress(h)
    text = corrupt(json.loads(path.read_text()))
    path.write_bytes(text if isinstance(text, bytes) else json.dumps(text).encode())
    code, out = run_status(h, capsys)
    assert code == 0
    assert "review progress: unreadable (" in out


# --- live lines on stderr ---


def test_a_manual_review_prints_each_judge_change_on_stderr(h, capsys):
    h.pin()
    assert main(["review", "--repo", str(h.root)]) == 0
    err = capsys.readouterr().err.splitlines()
    for judge in JUDGES:
        assert [line for line in err if line.startswith(f"review-loop: {judge} ")] == [
            f"review-loop: {judge} preparing",
            f"review-loop: {judge} running (attempt 1)",
            f"review-loop: {judge} done",
        ]


def test_a_manual_review_prints_retries_and_evictions(h, capsys, monkeypatch):
    h.write_config("[reviewer]\ntimeout = 1\n")
    h.pin()
    monkeypatch.setenv("FAKE_MODE_CORRECTNESS", "hang")
    main(["review", "--repo", str(h.root)])
    err = capsys.readouterr().err
    assert "review-loop: correctness retrying (attempt 2: timeout)" in err
    assert "review-loop: correctness evicted (timeout)" in err


def test_the_hook_prints_no_progress_on_stderr(h, capsys):
    h.pin()
    h.write("src/app.py", "def run(x):\n    return 2\n")
    hooks.handle_hook("claude", json.dumps({"session_id": "s1", "cwd": str(h.root)}))
    assert capsys.readouterr().err == ""
    assert read_progress(h)["state"] == "finished"
