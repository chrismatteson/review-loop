"""Every subprocess review-loop starts: one runner, one registry of live process groups, one deadline.

Each child runs in its own session, so killing its process group also kills whatever it started (an
engine CLI's tool calls, a test runner's workers). A timeout, the review's deadline and a signal to the
hook all end the same way: SIGTERM to the group, a short grace, then SIGKILL. Commands are argv lists,
never a shell.

The registry is module state, not an object passed around, because the signal handler has to find every
live group from wherever the signal lands, and the judges run in threads.
"""

from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import threading
import time
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from pathlib import Path
from types import FrameType
from typing import Any

from .textio import read_text

# How long a group gets between SIGTERM and SIGKILL: enough for an engine CLI to flush and exit.
GRACE = 2.0
# How often a waiting runner looks at the interrupt flag; also the longest a signal waits to be seen
# by a judge thread, which Python's signal handler cannot reach directly.
_POLL = 0.25
# Written to the reaper's pipe by a review that finished normally: its children are all gone already.
_FINISHED = b"f"
# `ps -o etime=` shows whole seconds, and the record's clock and ps's are read a moment apart.
_AGE_SLACK = 2
SIGNALS = (signal.SIGTERM, signal.SIGINT, signal.SIGHUP)


class Halted(Exception):
    """The review was stopped from outside the work: `why` is what the ledger records."""

    why = "halted"


class DeadlineExceeded(Halted):
    """The review ran out of its overall time budget (`[review] deadline`)."""

    why = "deadline"


class ReviewInterrupted(Halted):
    """The hook got SIGTERM, SIGINT or SIGHUP (the host gave up on it, or a human pressed Ctrl-C)."""

    why = "interrupted"


class ProcessTimeout(Exception):
    """A command ran past its own timeout and was killed with its process group."""


class Deadline:
    """A point in time the whole review must end by."""

    def __init__(self, seconds: float) -> None:
        """Start the clock now with a budget of `seconds`."""
        self.started = time.monotonic()
        self.seconds = seconds

    @property
    def remaining(self) -> float:
        """The seconds left (negative once it has passed)."""
        return self.started + self.seconds - time.monotonic()


# Reentrant: the signal handler runs in the main thread, possibly while that thread holds the lock.
_lock = threading.RLock()
_groups: set[int] = set()  # process group id of every live child
_record: Path | None = None
_deadline: Deadline | None = None
_interrupted = threading.Event()


@contextmanager
def enforce_deadline(seconds: float) -> Iterator[Deadline]:
    """Make every `run_process` inside the block end by `seconds` from now; yield the clock."""
    global _deadline
    previous, _deadline = _deadline, Deadline(seconds)
    try:
        yield _deadline
    finally:
        _deadline = previous


@contextmanager
def record_processes(path: Path) -> Iterator[None]:
    """Append each child's group start and end to `path` while the block runs; reap them if we are SIGKILLed.

    A hook killed with SIGKILL runs no cleanup, and its children live on in their own sessions. A reaper
    process (`reap_when_closed`) kills them from this file as soon as we are gone; if the reaper is lost
    too, the next review finds them through the same file (`kill_recorded`).
    """
    global _record
    previous, _record = _record, path
    alive_marker = _start_reaper(path)
    finished = False
    try:
        yield
        finished = True
    finally:
        _record = previous
        # The only write end closing is the reaper's cue. After a normal finish every child has been
        # waited for, and after an exception they were killed below, in-process; either way a byte first
        # tells the reaper there is nothing to kill. SIGKILL writes nothing: plain EOF, and the reaper
        # kills what is recorded.
        try:
            if not finished and path.exists():  # no file: nothing was started
                # An exception may leave a judge running. Kill them here rather than leave it to the reaper:
                # the caller deletes the scratch dir holding the record as soon as we return, before the
                # reaper could read it.
                for left in kill_recorded(path, alive_until=time.time()):
                    print(
                        f"review-loop: could not check a recorded process: {left}", file=sys.stderr
                    )
        finally:
            try:
                os.write(alive_marker, _FINISHED)
            finally:
                os.close(alive_marker)


def _start_reaper(record: Path) -> int:
    """Start the reaper; return the write end of the pipe it watches.

    Only this process holds the write end. os.pipe() fds are non-inheritable, the reaper is given just the
    read end (`pass_fds`), and every later child is started with close_fds, so no judge or tool call can
    keep the pipe open and delay the EOF.
    """
    read_end, write_end = os.pipe()
    try:
        reaper = _spawn(
            [
                sys.executable,
                "-c",
                "import sys; from pathlib import Path; sys.path.insert(0, sys.argv[1]);"
                " from review_loop import procs;"
                " procs.reap_when_closed(int(sys.argv[2]), Path(sys.argv[3]))",
                str(Path(__file__).parents[1]),
                str(read_end),
                str(record),
            ],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            cwd=None,
            env=None,
            pass_fds=(read_end,),
        )
    except BaseException:
        os.close(write_end)
        raise
    finally:
        os.close(read_end)
    # The review does not wait for the reaper to start up, but the Popen must be waited for somewhere or
    # it warns (ResourceWarning) when collected. A thread does that; it ends when the reaper does, which is
    # as soon as it reads the pipe. Daemon: it must not hold up the exit of a review that was cut short.
    threading.Thread(target=reaper.wait, daemon=True).start()
    return write_end


def reap_when_closed(read_end: int, record: Path) -> None:
    """Block until every writer of `read_end` is gone, then kill the groups in `record`. The reaper's main.

    A review that finished normally writes `_FINISHED` first, and nothing is killed then.

    The reaper has a session of its own (see `_spawn`), so a signal to the review's group (Ctrl-C in the
    foreground, or the host killing the hook's group) cannot take it down before it has done its job.
    """
    if os.read(read_end, 1) == _FINISHED:
        return
    # The review was alive until about now; `kill_recorded` needs that for leaderless groups.
    died = time.time()
    # Plain EOF: the review was SIGKILLed. The record does not exist if that came before any child was
    # started, and then there is nothing to kill. (`kill_recorded` wraps the read error in a plain
    # OSError, so the missing file is checked here, not caught.)
    if not record.exists():
        return
    # Whatever `kill_recorded` could not check (say `ps` is missing) is dropped here: the reaper's stderr
    # is DEVNULL, so it has nowhere to report. The record stays in place, and the next review's
    # `_sweep_stale_scratch` runs the same check again and prints what it could not check.
    kill_recorded(record, alive_until=died)


def check_deadline() -> None:
    """Raise when the review has been interrupted or is past its deadline; otherwise return."""
    if _interrupted.is_set():
        raise ReviewInterrupted("the review was interrupted by a signal")
    if _deadline is not None and _deadline.remaining <= 0:
        raise DeadlineExceeded(f"the review ran past its deadline of {_deadline.seconds:g}s")


def run_process(
    argv: Sequence[str],
    *,
    cwd: Path | None,
    timeout: float | None,
    stdin: str | bytes | None = None,
    env: dict[str, str] | None = None,
    honor_halt: bool = True,
) -> subprocess.CompletedProcess[bytes]:
    """Run `argv` and return its exit status and output as bytes; the caller decides what failure means.

    `timeout` is the command's own cap (None: only the deadline). Past the cap the group is killed and
    ProcessTimeout raised; past the review's deadline it is killed and DeadlineExceeded raised; on a
    signal, ReviewInterrupted. OSError (no such binary) propagates. `honor_halt=False` ignores the
    deadline and interrupts (only `timeout` applies): for the cleanup that runs because of them.
    """
    if honor_halt:
        check_deadline()
    # A prompt can name a file whose name is not UTF-8 (a surrogate escape): sent escaped, not crashed on.
    data = stdin.encode("utf-8", errors="backslashreplace") if isinstance(stdin, str) else stdin
    proc = _spawn(
        list(argv),
        stdin=subprocess.PIPE if data is not None else subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        cwd=cwd,
        env=env,
    )
    _register(proc.pid, list(argv))
    started = time.monotonic()
    try:
        while True:
            own_left = None if timeout is None else started + timeout - time.monotonic()
            wait = _POLL if own_left is None else max(0.0, min(_POLL, own_left))
            try:
                out, err = proc.communicate(data, timeout=wait)
            except subprocess.TimeoutExpired:
                data = (
                    None  # communicate() keeps the unsent rest itself and refuses input on a retry
                )
                if own_left is not None and own_left <= 0:
                    raise ProcessTimeout(f"{argv[0]}: timed out after {timeout:g}s") from None
                _stamp_record()
                if honor_halt:
                    check_deadline()
                continue
            return subprocess.CompletedProcess(list(argv), proc.returncode, out, err)
    finally:
        _stop(proc)


def _spawn(
    argv: list[str],
    *,
    stdin: int,
    stdout: int,
    stderr: int,
    cwd: Path | None,
    env: dict[str, str] | None,
    pass_fds: Sequence[int] = (),
) -> subprocess.Popen[bytes]:
    """Start `argv` in a session of its own, so a signal to our group does not reach it."""
    return subprocess.Popen(
        argv,
        stdin=stdin,
        stdout=stdout,
        stderr=stderr,
        cwd=cwd,
        env=env,
        pass_fds=pass_fds,
        start_new_session=True,
    )


def _register(pgid: int, argv: list[str]) -> None:
    with _lock:
        _groups.add(pgid)
        # `argv` is for a human reading the record; `kill_recorded` never looks at it.
        _append_record({"pgid": pgid, "at": time.time(), "argv": argv})


def _append_record(entry: dict[str, Any]) -> None:
    """Add one JSON line to the record, if one is being kept. The caller holds `_lock`."""
    if _record is not None:
        with _record.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(entry) + "\n")


def _stamp_record() -> None:
    """Touch the record: its mtime is the last time the review was seen alive (`kill_recorded`'s bound)."""
    with _lock:
        if _record is not None:
            now = time.time()
            try:
                os.utime(_record, (now, now))
            except FileNotFoundError:
                pass  # the scratch dir is being removed: the review is over


def _stop(proc: subprocess.Popen[bytes]) -> None:
    """Kill what is left of `proc`'s group, reap it and close its pipes. Safe after a clean exit too.

    A group can outlive its leader (a background job the command started), so the group is killed even
    when the leader already exited.
    """
    try:
        if proc.poll() is None:
            _signal_group(proc.pid, signal.SIGTERM)
            try:
                proc.wait(timeout=GRACE)
            except subprocess.TimeoutExpired:
                pass  # SIGKILL below
        _signal_group(proc.pid, signal.SIGKILL)
        proc.wait()
        # Not in the `finally`: a stop cut short leaves the line open, and the group stays killable.
        with _lock:
            _append_record({"pgid": proc.pid, "ended": time.time()})
    finally:
        for pipe in (proc.stdin, proc.stdout, proc.stderr):
            if pipe is not None:
                pipe.close()
        with _lock:
            _groups.discard(proc.pid)


def _signal_group(pgid: int, signum: int) -> None:
    try:
        os.killpg(pgid, signum)
    except ProcessLookupError:
        pass  # the whole group is gone already
    except PermissionError:
        pass  # the id was reused by a process that is not ours: nothing of ours is left in it


def _interrupt_on_signal(signum: int, _frame: FrameType | None) -> None:
    with _lock:
        groups = list(_groups)
    for pgid in groups:
        _signal_group(pgid, signal.SIGTERM)  # each runner escalates to SIGKILL as it unwinds
    # Raise once: a second signal while the first unwinds must not abort the cleanup it triggered.
    if not _interrupted.is_set():
        _interrupted.set()
        raise ReviewInterrupted(f"the review was interrupted by {signal.Signals(signum).name}")


@contextmanager
def interrupt_on_signals() -> Iterator[None]:
    """Turn SIGTERM, SIGINT and SIGHUP into ReviewInterrupted in the main thread inside the block.

    The host sends one of these when it gives up on the hook; the default actions would leave the
    reviewers running and the stop unrecorded.
    """
    previous = {signum: signal.signal(signum, _interrupt_on_signal) for signum in SIGNALS}
    try:
        yield
    finally:
        for signum, handler in previous.items():
            signal.signal(signum, handler)
        _interrupted.clear()


def _parse_etime(text: str) -> int:
    """Seconds in a `ps` elapsed time, `[[dd-]hh:]mm:ss`; ValueError for anything else."""
    days, _, clock = text.rpartition("-")
    seconds = 0
    for part in clock.split(":"):
        seconds = seconds * 60 + int(part)
    return seconds + (int(days) * 86400 if days else 0)


def _list_groups() -> dict[int, dict[int, int]]:
    """Every running process as {process group id: {pid: seconds running}}, from one `ps` listing.

    Raises OSError (no `ps`), ProcessTimeout, or ValueError for a failed `ps` or output it cannot read.
    """
    shown = run_process(
        ["ps", "-A", "-o", "pid=,pgid=,etime="], cwd=None, timeout=10, honor_halt=False
    )
    if shown.returncode != 0:
        raise ValueError(f"ps exited with status {shown.returncode}")
    # No process has run since before 1970. A longer time is procps wrapping a negative difference: the
    # process started after `ps` read the uptime, so it is the youngest there is.
    impossible = time.time()
    groups: dict[int, dict[int, int]] = {}
    for row in shown.stdout.decode("utf-8", errors="replace").splitlines():
        if not row.strip():
            continue
        pid, pgid, etime = row.split()
        seconds = _parse_etime(etime)
        groups.setdefault(int(pgid), {})[int(pid)] = 0 if seconds > impossible else seconds
    return groups


def _replay_record(text: str) -> dict[int, float | None]:
    """Return the groups still open in a record: {pgid: its start line's time, or None if unusable}."""
    still_open: dict[int, float | None] = {}
    for line in text.splitlines():
        try:
            entry = json.loads(line)
        except json.JSONDecodeError:
            continue  # the dead hook may have been killed mid-line, or the file was damaged
        if not isinstance(entry, dict):
            continue
        pgid = entry.get("pgid")
        # bool is an int. Ids 0 and 1 are not ours: `killpg(0)` is our own group, and a damaged line
        # naming one would otherwise match kernel threads.
        if not isinstance(pgid, int) or isinstance(pgid, bool) or pgid <= 1:
            continue
        if "ended" in entry:
            still_open.pop(pgid, None)
            continue
        at = entry.get("at")
        still_open.pop(pgid, None)  # a reused id restarts the entry, and keeps listing order
        still_open[pgid] = at if isinstance(at, int | float) and not isinstance(at, bool) else None
    return still_open


def kill_recorded(path: Path, alive_until: float | None = None) -> list[str]:
    """Kill the groups a dead review left running; return what was not verified.

    The record holds a start line for each group and an end line once the runner stopped it. A group
    with a start and no end line is open. The kernel never gives a process group id to a new group
    while any process is still in the old one, so an open group that still has members has existed
    since its start line unless it ended and the id was reused. Two rules tell those apart without
    reading argv, which `ps` cannot show faithfully (newlines become spaces, non-ASCII becomes `?` under
    LC_ALL=C, `exec` changes what the leader runs):

    - the leader is present: kill if it has been running since before the start line (what we recorded);
    - the leader is gone: kill if some member has been running since before `alive_until`, the last
      moment the review was seen alive. `alive_until=None` means the record's mtime, which `run_process`
      refreshes every `_POLL` seconds (the sweep's case). The reaper and the exception path pass the
      time they know. Such a member started while the review lived, so it came from one of its judges.

    A group `ps` could not be asked about, or whose line has no usable time, is left alone and returned.

    Limits:
    - a group id reused by an unrelated group within `_AGE_SLACK` seconds can be killed wrongly;
    - a child whose line was not yet written when the review was killed is missed;
    - a process that left the group (its own session) is missed; the normal path does not kill those either;
    - in the sweep only, a leaderless group whose every member started after the last heartbeat is missed;
    - a wall clock stepped forward during the review can leak a group, and one stepped back can match a
      wrong one (only with a reused id).
    """
    still_open = _replay_record(read_text(path, OSError, errors="replace"))
    if not still_open:
        return []
    if alive_until is None:
        alive_until = path.stat().st_mtime
    asked = time.time()  # read before ps starts, never after
    try:
        groups = _list_groups()
    except (OSError, ProcessTimeout, ValueError) as exc:
        return [f"{pgid} ({exc})" for pgid in still_open]
    unverified: list[str] = []
    for pgid, at in still_open.items():
        members = groups.get(pgid)
        if not members:
            continue  # nothing runs in that group any more
        # No time: a line from an older version. A time after `asked`: the clock went back.
        if at is None or at > asked or alive_until > asked:
            unverified.append(f"{pgid} (no usable time in its record line)")
        elif pgid in members:
            if members[pgid] + _AGE_SLACK >= asked - at:
                _signal_group(pgid, signal.SIGKILL)
        elif max(members.values()) + _AGE_SLACK >= asked - alive_until:
            _signal_group(pgid, signal.SIGKILL)
    return unverified
