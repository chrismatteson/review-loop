"""What a running review is doing: each judge's state in `progress.json`, a heartbeat, and status lines.

A review can take many minutes with nothing to show for it. The judges' threads report each state change
here (`Progress.update`); every change, and a heartbeat every `HEARTBEAT_INTERVAL` seconds, rewrites
the state dir's `progress.json`, which `review-loop status` reads (`describe_progress`). An interactive
`review-loop review` also gets one stderr line per change; the hook does not, because hosts treat a
hook's stderr as a message, so there the file is the only channel.

The file holds states, counts, times and short fixed reasons only: never a prompt, a reply or a finding.
Judges and the agent can read the state dir, and they can write it too, so the reader validates
everything it shows. Writing progress is best effort: an OSError is reported once on stderr and the
review goes on, its outcome unchanged.
"""

from __future__ import annotations

import json
import os
import sys
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from . import procs, state
from .textio import read_text

PROGRESS_FILE = "progress.json"
# Seconds between heartbeats. Module state so tests can make it small.
HEARTBEAT_INTERVAL = 5.0
# Missed heartbeats plus slack before `status` calls a "running" review dead: a loaded machine can
# delay one beat, not several.
STALE_BEATS, STALE_SLACK = 3, 10.0

QUEUED, PREPARING, RUNNING, RETRYING = "queued", "preparing", "running", "retrying"
DONE, FAILED, EVICTED = "done", "failed", "evicted"
JUDGE_STATES = (QUEUED, PREPARING, RUNNING, RETRYING, DONE, FAILED, EVICTED)
_ENDED = (DONE, FAILED, EVICTED)
# Why an ask failed. A timeout evicts (the engine was killed); the others fail. Deadline and
# interrupt evictions use `procs.Halted.why`.
TIMEOUT, ENGINE_ERROR, UNUSABLE_REPLY = "timeout", "engine error", "unusable reply"
ENDED_EARLY = "the review ended before this judge did"

_TIME_FORMAT = "%Y-%m-%dT%H:%M:%SZ"  # as `state.format_now_utc` writes it
_JUDGE_FIELDS: dict[str, type] = {
    "state": str,
    "attempt": int,
    "retries": int,
    "retry_reason": str,
    "started": str,
    "finished": str,
    "reason": str,
}
_REVIEW_FIELDS: dict[str, type] = {
    "state": str,
    "round": int,
    "max_rounds": int,
    "engine": str,
    "pid": int,
    "started": str,
    "heartbeat": str,
    "finished": str,
    "judges": dict,
}


class Progress:
    """One round's judges and the file they are reported in. Every method is safe from any thread."""

    def __init__(
        self, path: Path, round_: int, max_rounds: int, judges: list[str], echo: bool
    ) -> None:
        """Start with every judge queued; nothing is written until `track` writes it."""
        now = state.format_now_utc()
        self._path = path
        self._echo = echo
        self._lock = threading.Lock()
        self._warned = False
        self._review: dict[str, Any] = {
            "state": "running",
            "round": round_,
            "max_rounds": max_rounds,
            "engine": "",
            "pid": os.getpid(),
            "started": now,
            "heartbeat": now,
            "finished": "",
        }
        self._judges: dict[str, dict[str, Any]] = {
            j: {
                "state": QUEUED,
                "attempt": 0,
                "retries": 0,
                "retry_reason": "",
                "started": "",
                "finished": "",
                "reason": "",
            }
            for j in judges
        }

    def set_engine(self, name: str) -> None:
        """Record the engine the judges run on, once it is chosen."""
        with self._lock:
            self._review["engine"] = name
            self._write()

    def update(self, judge: str, new_state: str, reason: str = "") -> None:
        """Move `judge` to `new_state`; `reason` is why it retries, failed or was evicted."""
        with self._lock:
            self._set(judge, new_state, reason)

    def end_unfinished(self, new_state: str, reason: str) -> None:
        """Move every judge that has not ended to `new_state` (the review is over for it)."""
        with self._lock:
            for judge, entry in self._judges.items():
                if entry["state"] not in _ENDED:
                    self._set(judge, new_state, reason)

    def _set(self, judge: str, new_state: str, reason: str) -> None:
        """Change one judge's state, write the file and echo the change; the caller holds the lock."""
        now = state.format_now_utc()
        entry = self._judges[judge]
        entry["state"] = new_state
        if new_state == PREPARING:
            entry["started"] = now
        elif new_state == RUNNING:
            entry["attempt"] = 1
        elif new_state == RETRYING:
            entry["attempt"] += 1
            entry["retries"] += 1
            entry["retry_reason"] = reason
        elif new_state in _ENDED:
            entry["finished"] = now
            entry["reason"] = reason
        self._write()
        if self._echo:
            _say(f"review-loop: {judge} {_describe_change(entry)}")

    def beat(self) -> None:
        """Refresh the heartbeat."""
        with self._lock:
            self._review["heartbeat"] = state.format_now_utc()
            self._write()

    def finish(self) -> None:
        """Mark the review finished; a judge still going by now failed (`ENDED_EARLY`)."""
        self.end_unfinished(FAILED, ENDED_EARLY)
        with self._lock:
            now = state.format_now_utc()
            self._review.update(state="finished", heartbeat=now, finished=now)
            self._write()

    def _write(self) -> None:
        """Write the file; the caller holds the lock."""
        try:
            state.write_atomic(
                self._path, json.dumps({**self._review, "judges": self._judges}, indent=2) + "\n"
            )
        except OSError as exc:
            if not self._warned:
                self._warned = True
                _say(f"review-loop: could not write review progress ({exc}); the review goes on")


def _say(line: str) -> None:
    try:
        print(line, file=sys.stderr, flush=True)
    except OSError:
        pass  # stderr is gone (a closed terminal): progress is not worth failing the review over


def _describe_change(entry: dict[str, Any]) -> str:
    if entry["state"] == RUNNING:
        return f"running (attempt {entry['attempt']})"
    if entry["state"] == RETRYING:
        return f"retrying (attempt {entry['attempt']}: {entry['retry_reason']})"
    if entry["state"] in (FAILED, EVICTED):
        return f"{entry['state']} ({entry['reason']})"
    return str(entry["state"])


@contextmanager
def track(
    root: Path, round_: int, max_rounds: int, judges: list[str], *, echo: bool
) -> Iterator[Progress]:
    """Report the judges of one round in `root`'s state dir for the block, with a heartbeat.

    The heartbeat thread is stopped and joined however the block ends. A deadline or a signal evicts
    the judges still going (each judge's thread records its own eviction first, when it gets to);
    any other exception leaves them failed (`ENDED_EARLY`).
    """
    progress = Progress(
        state.locate_state_dir(root) / PROGRESS_FILE, round_, max_rounds, judges, echo
    )
    progress.beat()
    stop = threading.Event()

    def beat_until_stopped() -> None:
        while not stop.wait(HEARTBEAT_INTERVAL):
            progress.beat()

    heartbeat = threading.Thread(
        target=beat_until_stopped, name="review-loop-heartbeat", daemon=True
    )
    heartbeat.start()
    try:
        yield progress
    except procs.Halted as exc:
        progress.end_unfinished(EVICTED, exc.why)
        raise
    finally:
        stop.set()
        heartbeat.join()
        progress.finish()


# --- reading it back, for `review-loop status` ---


class _Unreadable(Exception):
    pass


def describe_progress(root: Path) -> list[str]:
    """Return `status` lines for the running or last review's judges; [] when there is no progress file.

    A file that is not what `Progress` writes reads as unreadable, never as an error.
    """
    path = state.locate_state_dir(root) / PROGRESS_FILE
    if not path.exists():
        return []
    try:
        review = _load(path)
    except _Unreadable as exc:
        return [f"review progress: unreadable ({exc})"]
    now = datetime.now(UTC)
    lines = [_describe_review(review, now)]
    width = max((len(j) for j in review["judges"]), default=0)
    for name, judge in review["judges"].items():
        lines.append(f"  {_make_printable(name):<{width}}  {_describe_judge(judge, now)}")
    return lines


def _describe_review(review: dict[str, Any], now: datetime) -> str:
    head = (
        f"review: round {review['round']} of {review['max_rounds']}, "
        f"engine {_make_printable(review['engine']) or '(not chosen yet)'}, started {review['started']}"
    )
    if review["state"] == "finished":
        return f"{head}, finished {review['finished']}"
    silent = (now - _parse_time(review["heartbeat"])).total_seconds()
    if silent > STALE_BEATS * HEARTBEAT_INTERVAL + STALE_SLACK:
        return f"{head}: appears to have died (stale: no heartbeat for {_format_seconds(silent)})"
    if not _is_alive(review["pid"]):
        return f"{head}: appears to have died (stale: process {review['pid']} is not running)"
    return f"{head}: running (heartbeat {_format_seconds(silent)} ago, pid {review['pid']})"


def _describe_judge(judge: dict[str, Any], now: datetime) -> str:
    line = f"{judge['state']:<9}  attempt {judge['attempt']}, retries {judge['retries']}"
    if judge["started"]:
        end = _parse_time(judge["finished"]) if judge["finished"] else now
        line += f", {_format_seconds((end - _parse_time(judge['started'])).total_seconds())}"
    if judge["retry_reason"]:
        line += f", retried: {_make_printable(judge['retry_reason'])}"
    if judge["reason"]:
        line += f" ({_make_printable(judge['reason'])})"
    return line


def _is_alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True  # it exists, under another user
    return True


def _format_seconds(seconds: float) -> str:
    whole = max(0, int(seconds))
    return f"{whole // 60}m{whole % 60:02d}s" if whole >= 60 else f"{whole}s"


def _make_printable(text: str) -> str:
    # The file is writable by the agent: keep terminal control sequences off the human's screen.
    return "".join(c if c.isprintable() else "?" for c in text)[:200]


def _parse_time(text: str) -> datetime:
    return datetime.strptime(text, _TIME_FORMAT).replace(tzinfo=UTC)


def _load(path: Path) -> dict[str, Any]:
    try:
        review: dict[str, Any] = json.loads(read_text(path, _Unreadable))
    except ValueError as exc:
        raise _Unreadable(str(exc)) from exc
    _check_fields(review, _REVIEW_FIELDS, "the file")
    if review["state"] not in ("running", "finished"):
        raise _Unreadable(f"unknown review state {review['state']!r}")
    if review["pid"] <= 0:
        raise _Unreadable(f"bad pid {review['pid']}")
    times = [review["started"], review["heartbeat"]] + [review["finished"]] * bool(
        review["finished"]
    )
    for name, judge in review["judges"].items():
        _check_fields(judge, _JUDGE_FIELDS, f"judge {name!r}")
        if judge["state"] not in JUDGE_STATES:
            raise _Unreadable(f"judge {name!r} has unknown state {judge['state']!r}")
        times += [t for t in (judge["started"], judge["finished"]) if t]
    for text in times:
        try:
            _parse_time(text)
        except ValueError:
            raise _Unreadable(f"bad time {text!r}") from None
    return review


def _check_fields(value: object, fields: dict[str, type], what: str) -> None:
    if not isinstance(value, dict):
        raise _Unreadable(f"{what} is not an object")
    for key, kind in fields.items():
        # bool is an int to isinstance, and no field here is a bool.
        if not isinstance(value.get(key), kind) or isinstance(value.get(key), bool):
            raise _Unreadable(f"{what}: {key} is missing or not a {kind.__name__}")
