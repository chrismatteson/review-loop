"""Per-repo state, kept outside the repo so the agent's working tree stays clean.

Location: `$REVIEW_LOOP_STATE_DIR` if set (tests), else
`$XDG_STATE_HOME/review-loop/<sha256(realpath root)[:16]>/`
(default `~/.local/state`). Files: `task.json` (the pinned task), `rounds.jsonl` (append-only ledger,
kept by `reset`), `criteria.pinned.md`, `reports/round-N.md` and `reports/round-N.<judge>.md` (each
judge's raw reply, kept for every decided round), `ESCALATION.md`, `review.lock` (held for
a whole review), `progress.json` (the judges' progress, `progress.py`) and `snapshots/<id>/` (one
review's clone, reply files and process record). Writes are atomic: files by tmp + os.replace, ledger
entries by one O_APPEND write of the whole line. Times are UTC ISO-8601.

The install record (`locate_install_record`) is not part of that: it lives beside the per-repo directories
as `$XDG_STATE_HOME/review-loop/installs/<sha256(realpath base)[:16]>.json`, because `install` and
`uninstall` work on a base (a repo or the home directory), a per-repo directory existing means "pinned" to
`loop` and `hooks`, and `reset` clears that directory but must not forget what install changed.
"""

from __future__ import annotations

import fcntl
import hashlib
import json
import os
import shutil
import tempfile
import time
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import IO, Any

from .textio import read_text

Task = dict[str, Any]

# Files every pinned task holds (possibly as ""), besides its criteria.
CONFIG_FILE = ".review-loop/config.toml"
BRIEF_FILE = ".review-loop/BRIEF.md"
# The pinned key of the user-level config. Not a path in the repo: the file lives wherever
# `config.locate_user_config` says, and that can differ between the shell that pinned and the hook.
USER_CONFIG_KEY = "$XDG_CONFIG_HOME/review-loop/config.toml"
# The pinned key of git's content-conversion setup (`gitwork.read_filter_config`), which is not a file.
GIT_FILTERS_KEY = "$GIT_CONFIG/filter.* and attributes files"
# Every pinned key that is neither the criteria (named by the task) nor a standards pack.
PINNED_NON_PACK_KEYS = (CONFIG_FILE, USER_CONFIG_KEY, BRIEF_FILE, GIT_FILTERS_KEY)
TASK_STATUSES = ("active", "passed", "escalated")
# The type of every field `loop.pin_task` writes. A task.json missing one or holding another type was
# not written by this review-loop (or was edited), and every reader indexes these fields directly.
_TASK_FIELDS: dict[str, type] = {
    "base": str,
    "criteria_path": str,
    "original_criteria": str,
    "pinned": dict,
    "status": str,
    "round": int,
    "round_base": int,
    "grants": int,
    "scores": list,
    "undecided_streak": int,
    "passed_fingerprint": str,
    "amendments": list,
    "pinned_at": str,
}


# The fields each kind of ledger entry is written with (by `loop` and `reset`), and their types.
_LEDGER_FIELDS: dict[str, dict[str, type]] = {
    "pin": {"base": str, "criteria_path": str},
    "amend": {"reason": str, "diff": str},
    "resume": {"round": int},
    "round": {"round": int, "score": int, "findings": list},
    "bounce": {"cause": str, "bounce": int, "findings": list},
    "undecided": {"why": str},
    "escalation": {"why": str, "round": int},
    "escalated": {"why": str, "detail": str},
    "unreviewed": {"why": str, "detail": str},
    "reset": {"head": str},
}
_FINDING_TEXT_FIELDS = ("judge", "title", "breaks", "evidence")


class StateError(Exception):
    """A state file exists but is not what review-loop wrote (corrupt JSON, wrong shape)."""


class ReviewBusy(Exception):
    """Another review of the same repo held the lock for longer than this one could wait."""


def format_now_utc() -> str:
    """Return the current time as UTC ISO-8601 with a `Z`, to the second."""
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def locate_state_dir(root: Path) -> Path:
    """Return the state directory for the repo at `root` (not created)."""
    override = os.environ.get("REVIEW_LOOP_STATE_DIR")
    if override:
        return Path(override)
    base = os.environ.get("XDG_STATE_HOME") or str(Path.home() / ".local" / "state")
    digest = hashlib.sha256(str(root.resolve()).encode()).hexdigest()[:16]
    return Path(base) / "review-loop" / digest


def locate_install_record(base: Path) -> Path:
    """Return the file recording what `install` changed under `base` (not created); see `install.py`."""
    state_home = os.environ.get("XDG_STATE_HOME") or str(Path.home() / ".local" / "state")
    digest = hashlib.sha256(str(base.resolve()).encode()).hexdigest()[:16]
    return Path(state_home) / "review-loop" / "installs" / f"{digest}.json"


def write_atomic(path: Path, content: str | bytes, mode: int | None = None) -> None:
    """Write `content` to `path` so a reader never sees a half-written file.

    Text is written as UTF-8. A file name that is not UTF-8 reaches reports as a surrogate escape
    (`gitwork.run_git`); it is written backslash-escaped, so every state file stays valid UTF-8 for its
    reader. Bytes are written as they are (a config's CRLF must come back). The file is created 0600
    unless `mode` says otherwise.
    """
    if isinstance(content, str):
        content = content.encode("utf-8", errors="backslashreplace")
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.")
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(content)
        if mode is not None:
            os.chmod(tmp, mode)
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def load_task(root: Path) -> Task | None:
    """Return the pinned task, or None when there is none."""
    path = locate_state_dir(root) / "task.json"
    if not path.is_file():
        return None
    try:
        task = json.loads(read_text(path, StateError))
    except (json.JSONDecodeError, RecursionError) as exc:
        raise StateError(f"{path}: {exc!r}") from exc
    if not isinstance(task, dict):
        raise StateError(f"{path}: not a JSON object")
    _upgrade_task(task)
    problem = _find_task_problem(task)
    if problem:
        raise StateError(
            f"{path} is not a task this review-loop wrote ({problem}); "
            "`review-loop reset` clears it, then `review-loop pin`"
        )
    return task


def _upgrade_task(task: Task) -> None:
    """Fill the fields a task file lacks, on the blocking side, where that is safe.

    `original_criteria`: until an amend, the pinned criteria are the original. After one they are not,
    and the original is not recoverable, so that task stays invalid and has to be re-pinned.

    The user config: pinned as absent. If there is one, the gate then blocks it as added since the pin
    until `pin --amend` accepts it, which is the safe side: it was read live before it was pinned.

    The git filter configuration: pinned as none configured, not as whatever is configured at first load,
    which could already be the hiding filter. A repo with a filter or an attributes file (Git LFS) then
    blocks once, until `pin --amend` accepts it.
    """
    pinned, path = task.get("pinned"), task.get("criteria_path")
    if isinstance(pinned, dict):
        pinned.setdefault(USER_CONFIG_KEY, "")
        pinned.setdefault(GIT_FILTERS_KEY, "")
    if (
        "original_criteria" not in task
        and task.get("amendments") == []
        and isinstance(pinned, dict)
        and isinstance(path, str)
        and isinstance(pinned.get(path), str)
    ):
        task["original_criteria"] = pinned[path]


def _find_task_problem(task: Task) -> str:
    """Return what is wrong with the shape of a loaded task.json, or "" when nothing is."""
    for key, kind in _TASK_FIELDS.items():
        if not isinstance(task.get(key), kind):
            return f"`{key}` is missing or not of type {kind.__name__}"
    if task["status"] not in TASK_STATUSES:
        return f"unknown status {task['status']!r}"
    pinned = task["pinned"]
    if not all(isinstance(k, str) and isinstance(v, str) for k, v in pinned.items()):
        return "`pinned` must map paths to text"
    missing = {
        task["criteria_path"],
        CONFIG_FILE,
        BRIEF_FILE,
        USER_CONFIG_KEY,
        GIT_FILTERS_KEY,
    } - pinned.keys()
    if missing:
        return f"`pinned` lacks {', '.join(sorted(missing))}"
    if not all(isinstance(n, int) for n in task["scores"]):
        return "`scores` must be a list of numbers"
    for amendment in task["amendments"]:
        if not (
            isinstance(amendment, dict)
            and all(isinstance(amendment.get(k), str) for k in ("reason", "diff"))
            and isinstance(amendment.get("changed"), list)
        ):
            return "every amendment needs a reason, a diff and the changed files"
        # Recorded since the user config was pinned; older amendments have none.
        sections = amendment.get("sections", {})
        if not (
            isinstance(sections, dict)
            and all(
                isinstance(v, list) and all(isinstance(n, str) for n in v)
                for v in sections.values()
            )
        ):
            return "an amendment's `sections` must map config files to table names"
    return ""


def save_task(root: Path, task: Task) -> None:
    """Persist the task."""
    write_atomic(
        locate_state_dir(root) / "task.json", json.dumps(task, indent=2, sort_keys=True) + "\n"
    )


def append_round(root: Path, entry: dict[str, Any]) -> None:
    """Append one entry to the ledger, stamped with the time (`at`).

    One write of the whole line to an O_APPEND descriptor, so two writers cannot interleave inside a
    line, and a crash leaves at most an unterminated last line. `read_rounds` ignores that line and the
    next append cuts it off, so it cannot glue itself to the front of a good entry.
    """
    path = locate_state_dir(root) / "rounds.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    line = (json.dumps({"at": format_now_utc(), **entry}, sort_keys=True) + "\n").encode("utf-8")
    fd = os.open(path, os.O_RDWR | os.O_APPEND | os.O_CREAT, 0o644)
    try:
        size = os.fstat(fd).st_size
        if size and os.pread(fd, 1, size - 1) != b"\n":
            os.ftruncate(fd, os.pread(fd, size, 0).rfind(b"\n") + 1)
        os.write(fd, line)
        os.fsync(fd)
    finally:
        os.close(fd)


def read_rounds(root: Path) -> list[dict[str, Any]]:
    """Return the ledger, oldest first."""
    path = locate_state_dir(root) / "rounds.jsonl"
    if not path.is_file():
        return []
    lines = read_text(path, StateError).split("\n")
    # The last element is "" after a final newline; anything else there is a line whose write was cut
    # off (the disk filled, the process died). It never completed, so it never happened.
    lines.pop()
    try:
        entries = [json.loads(line) for line in lines if line.strip()]
    except (json.JSONDecodeError, RecursionError) as exc:
        raise StateError(f"{path}: {exc!r}") from exc
    for number, entry in enumerate(entries, 1):
        problem = _find_entry_problem(entry)
        if problem:
            raise StateError(f"{path}: entry {number} is not one review-loop wrote ({problem})")
    return entries


def _find_entry_problem(entry: object) -> str:
    """Return what is wrong with the shape of one ledger entry, or "" when nothing is.

    Every reader indexes the fields of a known kind directly, so they are checked here, once. An unknown
    kind is left alone: nothing reads it.
    """
    if not isinstance(entry, dict):
        return "not a JSON object"
    kind = entry.get("kind")
    fields = _LEDGER_FIELDS.get(kind) if isinstance(kind, str) else None
    if fields is None:
        return ""
    for key, expected in fields.items():
        if not isinstance(entry.get(key), expected):
            return f"{kind} entry: `{key}` is missing or not of type {expected.__name__}"
    for finding in entry.get("findings", []):
        if not (
            isinstance(finding, dict)
            and all(isinstance(finding.get(k), str) for k in _FINDING_TEXT_FIELDS)
            and isinstance(finding.get("blocking"), bool)
        ):
            return f"{kind} entry: a finding lacks {', '.join(_FINDING_TEXT_FIELDS)} or blocking"
    return ""


def read_task_rounds(root: Path) -> list[dict[str, Any]]:
    """Return the ledger entries of the current task: those after the last `pin` or `reset` entry.

    `pin` and `reset` append a marker instead of deleting the ledger, so the history of earlier tasks
    stays on record.
    """
    entries = read_rounds(root)
    starts = [i for i, e in enumerate(entries) if e.get("kind") in ("pin", "reset")]
    return entries[starts[-1] + 1 :] if starts else entries


def select_window_rounds(
    rounds: list[dict[str, Any]], task: dict[str, Any]
) -> list[dict[str, Any]]:
    """Return the decided rounds of the task's current round window: those after `round_base`.

    Resume, amend and new work after a pass restart the window (`loop._restart_window`); convergence
    is judged on this list, so it always matches `task["scores"]`.
    """
    base = int(task.get("round_base", 0))
    return [r for r in rounds if r.get("kind") == "round" and int(r.get("round", 0)) > base]


def write_report(root: Path, name: str, text: str) -> Path:
    """Write a report file under the state dir (`reports/<name>` or a top-level name) and return it."""
    path = locate_state_dir(root) / name
    write_atomic(path, text)
    return path


def locate_snapshots_dir(root: Path) -> Path:
    """Return the directory each review's scratch dir (`snapshots/<id>/`) is created in."""
    return locate_state_dir(root) / "snapshots"


def wait_for_flock(
    target: int | IO[str], wait: float, error: type[Exception], message: str
) -> None:
    """Take an exclusive flock on `target` (a descriptor or file), waiting up to `wait` seconds.

    Raises `error(message)` when it is still held then. Only "held" is caught here: any other OSError
    from flock is the caller's to report. An flock is released by the kernel when its holder dies, so
    a killed process cannot leave `target` locked.
    """
    give_up = time.monotonic() + wait
    while True:
        try:
            fcntl.flock(target, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return
        except BlockingIOError:
            if time.monotonic() >= give_up:
                raise error(message) from None
            time.sleep(0.2)


@contextmanager
def lock_review(root: Path, wait: float) -> Iterator[None]:
    """Hold the repo's review lock for the block, waiting up to `wait` seconds for it.

    Two stops of the same repo (two sessions, or a manual review during a hook) would otherwise
    interleave their rounds and delete each other's snapshots.
    """
    path = locate_state_dir(root) / "review.lock"
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a") as handle:
        wait_for_flock(
            handle,
            wait,
            ReviewBusy,
            f"another review of this repo is still running after {wait:g}s",
        )
        try:
            yield
        finally:
            fcntl.flock(handle, fcntl.LOCK_UN)


def reset(root: Path, head: str) -> bool:
    """Drop the repo's task and every state file but the ledger; return whether there was anything.

    The ledger is kept and gets a `reset` entry with `head` (the commit HEAD is at, "" before the first
    one), so dropping a task is on record, and work committed after it still counts as unreviewed
    (`loop`'s check for work without a pin). A ledger that does not read is kept beside it as
    `rounds.jsonl.corrupt`, so `reset` is still the way out of a corrupt state dir.
    """
    directory = locate_state_dir(root)
    ledger, corrupt = directory / "rounds.jsonl", directory / "rounds.jsonl.corrupt"
    rest = (
        [p for p in directory.iterdir() if p not in (ledger, corrupt)] if directory.is_dir() else []
    )
    if not rest:
        return False
    for path in rest:
        if path.is_dir() and not path.is_symlink():
            shutil.rmtree(path)
        else:
            path.unlink()
    try:
        read_rounds(root)
    except StateError:
        ledger.replace(corrupt)
    append_round(root, {"kind": "reset", "head": head})
    return True
