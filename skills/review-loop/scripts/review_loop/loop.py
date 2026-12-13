"""The review loop: pin a task, then on each stop run the gate, the judges, and decide.

`run_review` is the one entry point the hooks and `review-loop review` share. State lives in `state.py`;
this module owns the rules: what counts as a round, when to escalate, when a stop is simply allowed.
"""

from __future__ import annotations

import difflib
import json
import os
import shutil
import sys
import uuid
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path
from typing import Any

from . import gitwork, procs, progress, prompts, report, state
from .config import (
    EXTENSION_TIMEOUT,
    Config,
    ConfigError,
    ReviewConfig,
    list_changed_sections,
    load_config,
    locate_repo_config,
    locate_user_config,
)
from .engines import Engine, EngineError, EngineTimeout, choose_engine
from .findings import (
    Finding,
    decide,
    is_usable_reply,
    to_findings,
    verify_citations,
)
from .gate import collect_pinned_files, label_pinned_file, run_gate
from .prompts import PromptError
from .standards import Resolved, StandardsError, resolve_standards
from .state import BRIEF_FILE, CONFIG_FILE, PINNED_NON_PACK_KEYS, USER_CONFIG_KEY
from .textio import read_text

# Bumped when a field of the extension payload is removed or changes meaning; adding one keeps it.
EXTENSION_SCHEMA_VERSION = 1


class Kind(StrEnum):
    """What the host is told to do with a stop."""

    PASS = "PASS"
    BLOCK = "BLOCK"
    ESCALATE = "ESCALATE"
    # Allowed without a passing review. Always recorded in the ledger and shown to the human.
    UNREVIEWED = "UNREVIEWED"
    # review-loop has no business here (not opted in, nothing changed): the only silent `{}`.
    NOT_APPLICABLE = "NOT_APPLICABLE"


# Short names for the members. They stay because the tests and this module use them throughout; new code
# outside this module, and any `match` (a bare name there is a capture pattern), spells `Kind.X`.
PASS, BLOCK, ESCALATE, UNREVIEWED, NOT_APPLICABLE = (
    Kind.PASS,
    Kind.BLOCK,
    Kind.ESCALATE,
    Kind.UNREVIEWED,
    Kind.NOT_APPLICABLE,
)
# Blocks that cost no model call (gate failure, unloadable config, no pin) are capped by counting the
# `bounce` entries at the ledger tail. The MAX_BOUNCES-th in a row gives up instead of blocking.
MAX_BOUNCES = 5
# "Pin first" is said once; the second no-pin stop in a row is allowed unreviewed.
MAX_NO_PIN_BOUNCES = 2
MAX_UNDECIDED = 3
MAX_GRANTS = 2
DEFAULT_CRITERIA = ".review-loop/CRITERIA.md"
# What the agent can get wrong in a file it wrote: blocks with the message, so the agent fixes it instead
# of the gate switching itself off (ENG-010).
# An unreadable file in the repo is the agent's to fix as well: allowing the stop would make `chmod 000`
# a way to skip review.
_USER_INPUT_ERRORS = (ConfigError, StandardsError, PromptError, gitwork.UnreadableFile)


class TaskError(Exception):
    """A pin or amend could not be done."""


@dataclass
class Outcome:
    """What a review decided."""

    kind: Kind
    reason: str = ""
    round: int = 0
    max_rounds: int = 0
    findings: list[Finding] = field(default_factory=list)
    report_path: str = ""
    undecided: bool = False
    # Set on an escalation: what the human should do (`report.recommend`).
    recommendation: str | None = None
    # For the human only, never the agent: the amendments of an amended task, and the judges' notes (design
    # conflicts, unverifiable claims, FAILs without evidence), set on a pass or an escalation.
    note: str = ""
    # Set on an outcome that repeats an earlier verdict (a cached pass, a re-reported escalation): the
    # `[hooks]` commands run once per verdict, so not for these.
    replayed: bool = False


def allow_unreviewed(
    root: Path | None, why: str, detail: str, *, fingerprint: str = "", report_path: str = ""
) -> Outcome:
    """Allow a stop that has no passing review. The one place such a stop is recorded and worded.

    `why` is "escalated" (a stop while the task waits for `review-loop resume`), "no-pin", "environment",
    "bounces", "deadline" (time ran out outside a task's review: a task's own review that runs out is an
    undecided round instead), "interrupted" (a signal) or "busy" (another review of the repo held the lock
    past the deadline). The ledger gets an `escalated` or `unreviewed` entry (with the work's fingerprint
    when known, so work done after an escalation is on record) and the host shows the reason to the human.
    """
    reason = f"review-loop allowed this stop without a passing review ({why}): {detail}"
    if report_path:
        reason += f"\nReport: {report_path}"
    if root is not None:
        entry = {
            "kind": "escalated" if why == "escalated" else "unreviewed",
            "why": why,
            "detail": detail,
        }
        if fingerprint:
            entry["fingerprint"] = fingerprint
        try:
            state.append_round(root, entry)
        except OSError as exc:  # the state dir is the failing environment: still tell the human
            reason += f"\n(could not record this in the ledger: {exc})"
    return Outcome(UNREVIEWED, reason, report_path=report_path)


# --- pin / amend ---


def _read_criteria(root: Path, rel: str) -> str:
    path = root / rel
    text = read_text(path, TaskError) if path.is_file() else ""
    if not text.strip():
        raise TaskError(f"criteria file {rel} is missing or empty")
    return text


def _freeze(root: Path, criteria_path: str) -> dict[str, str]:
    """Return the files to pin, after checking the review could run with them.

    Raises on anything a review would trip over later (missing criteria, a config or standards file that
    does not load, a pack that is not there), so the problem is reported at `pin`, not on every stop.
    """
    _read_criteria(root, criteria_path)
    config = load_config(root)
    resolve_standards(config)
    return collect_pinned_files(root, criteria_path, config)


def _refuse_repin(root: Path, task: state.Task) -> None:
    """Raise unless the current task passed and nothing changed since: only then may `pin` replace it.

    Replacing an unfinished task would move the base past unreviewed work and drop its escalation, which
    the agent under review could otherwise do to itself.
    """
    if task["status"] == "escalated":
        raise TaskError(
            "the task is escalated: only the human can `review-loop resume` it (or `review-loop reset` to "
            "drop it); change the criteria with `review-loop pin --amend --reason ...`"
        )
    if task["status"] != "passed":
        raise TaskError(
            "a task is already pinned and has not passed: change its criteria with "
            "`review-loop pin --amend --reason ...` (the human can `review-loop reset` to drop it)"
        )
    if gitwork.fingerprint_changes(root, task["base"]) != task["passed_fingerprint"]:
        raise TaskError(
            "the task passed, but the work changed since: stop to have it reviewed before pinning a new task"
        )


def pin_task(
    root: Path, base_ref: str | None = None, criteria_path: str = DEFAULT_CRITERIA
) -> dict[str, Any]:
    """Start a new task: base = `base_ref` (default HEAD), the review's inputs frozen, round 0.

    The ledger is kept: a `pin` entry starts the new task's part of it (`state.read_task_rounds`).
    """
    if not gitwork.find_head_sha(root):
        raise TaskError(_NO_COMMIT_YET)
    current = state.load_task(root)
    if current is not None:
        _refuse_repin(root, current)
    pinned = _freeze(root, criteria_path)
    base = gitwork.resolve_ref(root, base_ref) if base_ref else gitwork.read_head_sha(root)
    task: state.Task = {
        "base": base,
        "criteria_path": criteria_path,
        # Kept as pinned through every amend: judges grade against the original (`prompts`).
        "original_criteria": pinned[criteria_path],
        "pinned": pinned,
        "status": "active",
        "round": 0,
        "round_base": 0,
        "grants": 0,
        "scores": [],
        "undecided_streak": 0,
        "passed_fingerprint": "",
        "amendments": [],
        "pinned_at": state.format_now_utc(),
    }
    state.append_round(root, {"kind": "pin", "base": base, "criteria_path": criteria_path})
    state.write_report(root, "criteria.pinned.md", pinned[criteria_path])
    state.save_task(root, task)
    return task


def _render_diff(old: str, new: str, label: str) -> str:
    return "".join(
        difflib.unified_diff(
            old.splitlines(keepends=True),
            new.splitlines(keepends=True),
            f"{label} (pinned)",
            f"{label} (amended)",
        )
    )


def amend_task(root: Path, reason: str) -> dict[str, Any]:
    """Accept the current criteria, configs, brief, packs and git filter setup as pinned; log the diff.

    Any of them may be the change. An active task gets a fresh round window; an escalated one stays
    escalated until the human runs `review-loop resume`.
    """
    task = state.load_task(root)
    if task is None:
        raise TaskError("no pinned task; run `review-loop pin` first")
    pinned = _freeze(root, task["criteria_path"])
    old: dict[str, str] = task["pinned"]
    changed = sorted(k for k in old.keys() | pinned.keys() if old.get(k) != pinned.get(k))
    if not changed:
        raise TaskError(
            "criteria, repo and user config, brief, standards packs and git filter/attributes "
            "configuration are unchanged since the pin; "
            "nothing to amend"
        )
    diff = "".join(_render_diff(old.get(k, ""), pinned.get(k, ""), k) for k in changed)
    # Recorded now, while both texts are at hand: the human is told which tables an amend changed.
    sections = {
        key: list_changed_sections(where, old.get(key, ""), pinned[key])
        for key, where in (
            (CONFIG_FILE, locate_repo_config(root)),
            (USER_CONFIG_KEY, locate_user_config()),
        )
        if key in changed
    }
    task["amendments"].append(
        {"reason": reason, "changed": changed, "diff": diff, "sections": sections}
    )
    task["pinned"] = pinned
    if task["status"] != "escalated":
        _restart_window(task)
    state.save_task(root, task)
    state.append_round(root, {"kind": "amend", "reason": reason, "diff": diff})
    return task


def resume_task(root: Path) -> dict[str, Any]:
    """Restart the round window of an escalated task. Only the human runs this."""
    task = state.load_task(root)
    if task is None:
        raise TaskError("no pinned task; run `review-loop pin` first")
    if task["status"] != "escalated":
        raise TaskError("the task is not escalated; nothing to resume")
    _restart_window(task)
    state.save_task(root, task)
    state.append_round(root, {"kind": "resume", "round": task["round"]})
    return task


def _restart_window(task: dict[str, Any]) -> None:
    """Start a new round window: a fresh round budget and convergence history.

    Used by `resume`, by `pin --amend` on an active task, and by new work after a pass. The window's
    rounds are `state.select_window_rounds`, which the convergence checks read.
    """
    task.update(
        status="active",
        round_base=task["round"],
        grants=0,
        scores=[],
        undecided_streak=0,
    )


# --- one review ---


@dataclass
class _JudgeResult:
    judge: str
    findings: list[Finding]
    failure: str  # "" when the judge produced a usable reply
    reply: str = ""  # the judge's raw reply, kept in the reports; "" when it failed


def _ask_judge(
    engine: Engine,
    judge: str,
    prompt: str,
    snap: Path,
    config: Config,
    scratch: Path,
    tracker: progress.Progress,
) -> tuple[str, str, str]:
    """Return (reply, failure, cause): ask once more when the first ask fails or has no verdict.

    `cause` is the progress reason of the last failure. The second ask is skipped by the runner
    (DeadlineExceeded) when the review has no time left.
    """
    failure, cause = "", ""
    for attempt in range(2):
        if attempt:
            tracker.update(judge, progress.RETRYING, cause)
        try:
            reply = engine.run(
                prompt, snap, config.reviewer.model, config.reviewer.timeout, scratch
            )
        except EngineTimeout as exc:
            failure, cause = str(exc), progress.TIMEOUT
            continue
        except EngineError as exc:
            failure, cause = str(exc), progress.ENGINE_ERROR
            continue
        if is_usable_reply(reply):
            return reply, "", ""
        failure, cause = f"{judge}: reply had no VERDICT line or finding", progress.UNUSABLE_REPLY
    return "", failure, cause


def _run_one_judge(
    engine: Engine,
    judge: str,
    prompt: str,
    root: Path,
    base: str,
    config: Config,
    standards: Resolved,
    scratch: Path,
    tracker: progress.Progress,
) -> _JudgeResult:
    # One snapshot per judge: judges may run commands, and one judge's edits (a scratch file, a build
    # output, a "fix") must not change what another is reviewing. Made here, in the judge's thread, so
    # the clones are made in parallel and the review's deadline is not spent on them one after another.
    # Removed on return, also on an interrupt or the deadline; a review killed outright leaves them for
    # `_sweep_stale_scratch`.
    tracker.update(judge, progress.PREPARING)
    try:
        with gitwork.checkout_snapshot(root, scratch, base, name=f"work-{judge}") as snap:
            tracker.update(judge, progress.RUNNING)
            reply, failure, cause = _ask_judge(
                engine, judge, prompt, snap, config, scratch, tracker
            )
            if failure:
                # A timed-out engine was killed, not merely unhelpful: that is an eviction.
                ended = progress.EVICTED if cause == progress.TIMEOUT else progress.FAILED
                tracker.update(judge, ended, cause)
                return _JudgeResult(judge, [], failure)
            found = to_findings(
                judge,
                decide(reply),
                [r.key for r in standards.rules],
                [r.key for r in standards.select_must()],
                config.review.craft_blocking,
            )
            result = _JudgeResult(judge, verify_citations(found, snap), "", reply)
            tracker.update(judge, progress.DONE)
            return result
    except procs.Halted as exc:
        tracker.update(judge, progress.EVICTED, exc.why)
        raise


def _describe_passed_gate(config: Config) -> str:
    checks = "".join(f"\n- `{c}`: passed" for c in config.gate.checks)
    return (
        "### Mechanical gate (already passed, do not repeat it)\n\nThe criteria are unchanged since the pin, "
        f"no test was deleted, removed or skipped versus the base.{checks}"
    )


def _reuse_pass_or_restart_window(root: Path, task: state.Task, fingerprint: str) -> Outcome | None:
    """Return a PASS when the work is unchanged since the task passed; else None, so the review runs.

    A passed task whose work changed since gets a fresh round window, saved here.
    """
    if task["status"] == "passed":
        if task["passed_fingerprint"] == fingerprint:
            return Outcome(
                PASS, "unchanged since the last passing review", task["round"], replayed=True
            )
        _restart_window(task)
        state.save_task(root, task)
    return None


def _escalate(
    root: Path, task: state.Task, why: str, latest: list[Finding], max_rounds: int
) -> Outcome:
    task["status"] = "escalated"
    state.save_task(root, task)
    rounds = state.read_task_rounds(root)
    text = report.render_escalation_report(
        why, task, rounds, latest, str(state.locate_state_dir(root) / "reports")
    )
    path = _write_report(root, "ESCALATION.md", text)
    state.append_round(root, {"kind": "escalation", "why": why, "round": task["round"]})
    recommendation = report.recommend(why, task["scores"], state.select_window_rounds(rounds, task))
    return Outcome(
        ESCALATE, text, task["round"], max_rounds, latest, str(path), recommendation=recommendation
    )


def _handle_escalated_task(root: Path, task: state.Task, manual: bool) -> Outcome:
    # A review must not resume an escalation: the agent can run one, so only `review-loop resume` does.
    # Nothing here reads the config, so a config broken after the escalation cannot hold the agent.
    path = state.locate_state_dir(root) / "ESCALATION.md"
    if not manual:
        detail = "the task is escalated and waits for the human to run `review-loop resume`"
        try:
            fingerprint = gitwork.fingerprint_changes(root, task["base"])
        except gitwork.UnreadableFile as exc:
            # The stop is allowed either way; the record says why the work is not fingerprinted.
            fingerprint, detail = "", f"{detail} (work not fingerprinted: {exc})"
        return allow_unreviewed(
            root, "escalated", detail, fingerprint=fingerprint, report_path=str(path)
        )
    report_text = read_text(path, OSError, errors="replace") if path.is_file() else ""
    reason = (
        "review-loop: this task is escalated; only the human can resume it (`review-loop resume`).\n\n"
        f"{report_text}"
    )
    return Outcome(ESCALATE, reason.strip(), task["round"], report_path=str(path), replayed=True)


def _has_unpinned_work(root: Path) -> bool:
    """Return whether there is work no task covers: changes in the tree, or commits since a `reset`."""
    resets = [e for e in state.read_rounds(root) if e.get("kind") == "reset"]
    return gitwork.has_work_changes(root, since=resets[-1]["head"] if resets else None)


# Both messages about an unborn HEAD give this step, word for word.
_COMMIT_THEN_PIN = "commit once (git add -A && git commit -m initial), then run `review-loop pin`"
_NO_COMMIT_YET = f"this repo has no commit yet; {_COMMIT_THEN_PIN}"


def _describe_unpinned_changes(root: Path) -> str:
    """Return the block reason's first part: write the criteria, then pin (commit first if HEAD is unborn)."""
    if not gitwork.find_head_sha(root):
        # `pin` measures from HEAD, so it needs a commit to measure from (`pin_task`).
        return (
            "review-loop: this repo has unreviewed changes but no pinned criteria, and no commit yet. "
            f"Write the definition of done in {DEFAULT_CRITERIA}, then {_COMMIT_THEN_PIN},"
        )
    return (
        "review-loop: this repo has unreviewed changes but no pinned criteria. "
        f"Write the definition of done in {DEFAULT_CRITERIA}, run `review-loop pin`,"
    )


def _block_until_pinned(root: Path, session_id: str, stop_hook_active: bool) -> Outcome:
    if not _has_unpinned_work(root):
        return Outcome(NOT_APPLICABLE, "no pinned task and no changes")
    if stop_hook_active:
        # The host says this stop follows one we blocked: say so rather than block it again.
        return allow_unreviewed(root, "no-pin", "changes were made without a pinned task")
    _, gave_up = _record_bounce(
        root, None, "no-pin", [], 0, limit=MAX_NO_PIN_BOUNCES, session=session_id
    )
    if gave_up:
        return gave_up
    return Outcome(BLOCK, f"{_describe_unpinned_changes(root)} then stop again.")


def _report_unpinned_changes(root: Path) -> Outcome:
    """`review-loop review` with no pinned task: a block when there is work, like the Stop hook.

    On an advisory host the agent reads the exit code as the verdict, so unreviewed changes must not
    come back as 0. No bounce is recorded: the hook's bounce limit is for the stops it blocks.
    """
    if not _has_unpinned_work(root):
        return Outcome(NOT_APPLICABLE, "no pinned task and no changes")
    return Outcome(
        BLOCK, f"{_describe_unpinned_changes(root)} then run `review-loop review` again."
    )


def load_effective_config(root: Path, task: state.Task | None) -> Config:
    """Return the config a review runs with: both layers as pinned, not as the agent left them."""
    if task is None:
        return load_config(root)
    return load_config(root, task["pinned"][CONFIG_FILE], task["pinned"][USER_CONFIG_KEY])


def _is_enabled(root: Path, config: Config, task: state.Task | None) -> bool:
    # A pinned task lives outside the repo, so deleting `.review-loop/` cannot switch the gate off.
    return task is not None or (root / ".review-loop").is_dir() or config.gate.enforce == "always"


def run_review(
    root: Path,
    host: str,
    *,
    session_id: str = "",
    stop_hook_active: bool = False,
    manual: bool = False,
) -> Outcome:
    """Review the work in `root` once and return what to do about it.

    The whole review, waiting for the repo's lock included, ends by `[review] deadline`. A task's review
    that hits it is an undecided round (`_review_task`). A review interrupted by a signal, one that waits
    out the deadline behind another review of the same repo, or one that hits it outside a task's review
    has its processes killed and allows the stop unreviewed: never a pass. The judges' progress goes to
    the state dir (`progress`), and for a `manual` review also to stderr.
    """
    try:
        with (
            procs.enforce_deadline(_read_deadline_seconds(root)) as clock,
            _lock_and_make_scratch(root, clock) as scratch,
        ):
            outcome = _review(root, host, scratch, session_id, stop_hook_active, manual)
    except procs.Halted as exc:
        return allow_unreviewed(root, exc.why, str(exc))
    except state.ReviewBusy as exc:
        return allow_unreviewed(root, "busy", str(exc))
    _run_extension(root, outcome)
    return outcome


def build_extension_payload(
    outcome: Outcome, root: Path, task: state.Task | None
) -> dict[str, Any]:
    """Return the JSON an extension command receives on stdin: the contract in docs/extending.md."""
    return {
        "schema_version": EXTENSION_SCHEMA_VERSION,
        "outcome": str(outcome.kind).lower(),
        "repo": str(root),
        "round": outcome.round,
        "max_rounds": outcome.max_rounds,
        "scores": list(task["scores"]) if task else [],
        "findings": [f.to_dict() for f in outcome.findings],
        "report_path": outcome.report_path,
        "recommendation": outcome.recommendation,
    }


def _run_extension(root: Path, outcome: Outcome) -> None:
    """Run the `[hooks]` command for a verdict this review just reached; never change the verdict.

    It runs after the lock and the review's deadline are released, on its own clock (EXTENSION_TIMEOUT),
    which `config.MAX_DEADLINE` leaves room for inside the hook timeout. A signal that arrives while it
    runs kills it and is dropped: the verdict is already recorded and the host is owed its answer.
    """
    if outcome.replayed or outcome.kind not in (PASS, BLOCK, ESCALATE):
        return
    try:
        task = state.load_task(root)
        hooks = load_effective_config(root, task).hooks
    except (ConfigError, state.StateError) as exc:
        print(f"review-loop: {exc}", file=sys.stderr)
        return
    command = {PASS: hooks.on_pass, BLOCK: hooks.on_block, ESCALATE: hooks.on_escalate}[
        outcome.kind
    ]
    if not command:
        return
    payload = build_extension_payload(outcome, root, task)
    try:
        result = procs.run_process(
            command, cwd=root, timeout=EXTENSION_TIMEOUT, stdin=json.dumps(payload)
        )
    except (OSError, procs.ProcessTimeout, procs.Halted) as exc:
        print(f"review-loop: extension command {command[0]} failed: {exc}", file=sys.stderr)
        return
    if result.returncode != 0:
        print(
            f"review-loop: extension command {command[0]} failed: exit {result.returncode}",
            file=sys.stderr,
        )


def _read_deadline_seconds(root: Path) -> int:
    """Return `[review] deadline` as pinned. Read before taking the lock, so waiting for it counts.

    A task or config that does not load gets the default here; the review reports the error itself.
    """
    try:
        return load_effective_config(root, state.load_task(root)).review.deadline
    except (ConfigError, state.StateError):
        return ReviewConfig().deadline


@contextmanager
def _lock_and_make_scratch(root: Path, clock: procs.Deadline) -> Iterator[Path]:
    """Hold the repo's review lock, clear what a killed review left, and yield this review's scratch dir.

    A repo without a state dir has no task, so no check or judge runs for it: it is not locked, and is
    given no state dir just for having been looked at. The scratch dir then is never created.
    """
    scratch = state.locate_snapshots_dir(root) / f"{os.getpid()}-{uuid.uuid4().hex[:8]}"
    if not state.locate_state_dir(root).is_dir():
        yield scratch
        return
    with state.lock_review(root, clock.remaining):
        _sweep_stale_scratch(root)
        scratch.mkdir(parents=True)
        try:
            with procs.record_processes(scratch / "processes"):
                yield scratch
        finally:
            shutil.rmtree(scratch, ignore_errors=True)


def _sweep_stale_scratch(root: Path) -> None:
    """Remove what earlier reviews left: with the lock held, every other scratch dir is stale.

    Only a review killed with SIGKILL leaves one. Its reaper (`procs.record_processes`) normally killed the
    reviewers already; this is the backstop for a reaper that died too, so any still running are killed
    first, from the record it kept.
    """
    directory = state.locate_snapshots_dir(root)
    if not directory.is_dir():
        return
    for stale in sorted(directory.iterdir()):
        record = stale / "processes"
        if record.is_file():
            for left in procs.kill_recorded(record):
                print(f"review-loop: left a process of a killed review: {left}", file=sys.stderr)
        shutil.rmtree(stale, ignore_errors=True)


def _review(
    root: Path,
    host: str,
    scratch: Path,
    session_id: str,
    stop_hook_active: bool,
    manual: bool,
) -> Outcome:
    task = state.load_task(root)
    if task is not None and task["status"] == "escalated":
        return _handle_escalated_task(root, task, manual)
    try:
        config = load_effective_config(root, task)
        if not _is_enabled(root, config, task):
            return Outcome(
                NOT_APPLICABLE, "review-loop is not enabled for this repo (no .review-loop/)"
            )
        if task is None:
            if manual:
                return _report_unpinned_changes(root)
            return _block_until_pinned(root, session_id, stop_hook_active)
        return _attach_human_note(
            root, task, _review_task(root, host, task, config, scratch, manual)
        )
    except _USER_INPUT_ERRORS as exc:
        if task is None and not (root / ".review-loop").is_dir():
            return Outcome(
                NOT_APPLICABLE, "review-loop is not enabled for this repo (no .review-loop/)"
            )
        # Allowing the stop would switch the gate off for as long as the file stays broken.
        outcome = _block_on_bad_input(root, task, exc)
        return _attach_human_note(root, task, outcome) if task is not None else outcome


def _attach_human_note(root: Path, task: state.Task, outcome: Outcome) -> Outcome:
    """Tell the human, on a pass or an escalation, what the agent and the judges left for them.

    That is the amendments since the pin, and what the judges reported without blocking (design
    conflicts, claims they could not verify). `pin --amend` is the agent's to run, and it can change the
    reviewer or the criteria. Each amend is in the ledger and the judges see the criteria diff, but a
    pass reached after one must not be silent. Neither must a judge's objection that is not a finding.
    """
    if outcome.kind not in (PASS, ESCALATE):
        return outcome
    reports_dir = str(state.locate_state_dir(root) / "reports")
    judge_notes = report.render_judge_notes(state.read_task_rounds(root), reports_dir)
    outcome.note = "\n\n".join(part for part in (_describe_amendments(task), judge_notes) if part)
    return outcome


def _describe_amendments(task: state.Task) -> str:
    if not task["amendments"]:
        return ""
    # Criteria, configs and brief first, then the packs by name, as the gate lists them.
    rank = {k: i for i, k in enumerate((task["criteria_path"], *PINNED_NON_PACK_KEYS))}
    lines = []
    for amendment in task["amendments"]:
        sections: dict[str, list[str]] = amendment.get("sections", {})
        changed = sorted(amendment["changed"], key=lambda k: (rank.get(k, len(rank)), k))
        what = [
            label_pinned_file(key, task["criteria_path"])
            + "".join(f" [{name}]" for name in sections.get(key, []))
            for key in changed
        ]
        lines.append(f'- "{amendment["reason"]}": changed {", ".join(what)}')
    return (
        f"review-loop: this task was amended {len(lines)} time(s) since its pin "
        "(`review-loop pin --amend`), so it was reviewed against amended inputs:\n"
        + "\n".join(lines)
    )


def _count_max_rounds(task: state.Task, config: Config) -> int:
    """Return the round this task's window ends at: the rounds before a resume, the cap, and the grants."""
    base: int = task["round_base"]
    grants: int = task["grants"]
    return base + config.review.max_rounds + grants


def _review_task(
    root: Path, host: str, task: state.Task, config: Config, scratch: Path, echo: bool
) -> Outcome:
    max_rounds = _count_max_rounds(task, config)
    try:
        fingerprint = gitwork.fingerprint_changes(root, task["base"])
        early = _reuse_pass_or_restart_window(root, task, fingerprint)
        if early:
            return early
        gate_findings = run_gate(root, task, config)
        if gate_findings:
            return _bounce_on_gate(root, task, gate_findings, max_rounds)
        return _review_round(root, host, task, config, fingerprint, scratch, echo)
    except procs.DeadlineExceeded as exc:
        # Running out of time is the review failing to run, like an engine that would not start: it
        # blocks, and MAX_UNDECIDED of them in a row escalate, so a review that always runs long cannot
        # wave the work through.
        return _record_undecided_round(root, task, str(exc), max_rounds, cause="deadline")


def _count_bounces_in_a_row(root: Path) -> int:
    count = 0
    for entry in reversed(state.read_task_rounds(root)):
        if entry.get("kind") != "bounce":
            break
        count += 1
    return count


def _record_bounce(
    root: Path,
    task: state.Task | None,
    cause: str,
    findings: list[Finding],
    max_rounds: int,
    limit: int = MAX_BOUNCES,
    session: str = "",
) -> tuple[int, Outcome | None]:
    """Record a block that cost no model call; return (bounces in a row, the give-up outcome or None).

    Such a block spends no round, so it has its own cap, counted from the ledger: the `limit`-th in a
    row escalates the task, or with no task allows the stop unreviewed, so nothing can hold the agent
    forever.
    """
    count = _count_bounces_in_a_row(root) + 1
    entry: dict[str, Any] = {"kind": "bounce", "cause": cause, "bounce": count}
    entry["findings"] = [f.to_dict() for f in findings]
    if session:
        entry["session"] = session
    state.append_round(root, entry)
    if count < limit:
        return count, None
    if task is not None:
        return count, _escalate(root, task, "bounces", findings, max_rounds)
    return count, allow_unreviewed(
        root, cause, f"blocked {count} times in a row without a pinned task"
    )


def _block_on_bad_input(root: Path, task: state.Task | None, exc: Exception) -> Outcome:
    if isinstance(exc, gitwork.UnreadableFile):
        title, hint = f"review-loop cannot read {exc.path}", "then stop again"
    else:
        what = {ConfigError: "config", StandardsError: "standards"}.get(type(exc), "judge prompts")
        title = f"review-loop cannot load its {what}"
        hint = (
            "fix it, then run `review-loop pin --amend --reason ...`"
            if task is not None
            else "fix it, then stop again"
        )
    finding = Finding(
        "gate",
        title,
        "acceptance: review-loop can review this work",
        f"{exc}\n{hint}",
        True,
        "gate",
    )
    # No max_rounds: it comes from the config that just failed to load.
    count, gave_up = _record_bounce(root, task, "input", [finding], 0)
    if gave_up:
        return gave_up
    reason = report.render_gate_reason([finding], count, MAX_BOUNCES)
    return Outcome(BLOCK, reason, task["round"] if task else 0, findings=[finding])


def _bounce_on_gate(
    root: Path, task: state.Task, findings: list[Finding], max_rounds: int
) -> Outcome:
    count, gave_up = _record_bounce(root, task, "gate", findings, max_rounds)
    if gave_up:
        return gave_up
    return Outcome(
        BLOCK,
        report.render_gate_reason(findings, count, MAX_BOUNCES),
        task["round"],
        max_rounds,
        findings,
    )


def _record_undecided_round(
    root: Path, task: state.Task, why: str, max_rounds: int, *, cause: str = ""
) -> Outcome:
    task["undecided_streak"] += 1
    entry = {"kind": "undecided", "why": why}
    if cause:
        entry["cause"] = cause
    state.append_round(root, entry)
    if task["undecided_streak"] >= MAX_UNDECIDED:
        return _escalate(root, task, "undecided", [], max_rounds)
    state.save_task(root, task)
    reason = report.render_undecided_reason(why, task["undecided_streak"], MAX_UNDECIDED)
    return Outcome(BLOCK, reason, task["round"], max_rounds, undecided=True)


def _run_judges(
    root: Path,
    host: str,
    task: state.Task,
    config: Config,
    round_: int,
    max_rounds: int,
    scratch: Path,
    tracker: progress.Progress,
) -> list[_JudgeResult]:
    engine = choose_engine(config.reviewer, host)
    tracker.set_engine(engine.name)
    pinned: dict[str, str] = task["pinned"]
    # The packs are read as pinned: the agent's edits to them since are the gate's business.
    packs = {
        (root / key).resolve(): text
        for key, text in pinned.items()
        if key not in (task["criteria_path"], *PINNED_NON_PACK_KEYS)
    }
    standards = resolve_standards(config, pinned=packs)
    ledger = [r for r in state.read_task_rounds(root) if r.get("kind") == "round"]
    brief = pinned[BRIEF_FILE]
    diff = prompts.summarize_diff(
        root, task["base"], gitwork.list_changed_files(root, task["base"])
    )
    judges = config.review.judges
    prompt_by_judge = {
        j: prompts.render_prompt(
            j,
            round_=round_,
            max_rounds=max_rounds,
            base=task["base"],
            original_criteria=task["original_criteria"],
            amendments=task["amendments"],
            brief=brief,
            standards=standards,
            diff=diff,
            gate_note=_describe_passed_gate(config),
            ledger=ledger,
        )
        for j in judges
    }
    with ThreadPoolExecutor(max_workers=len(judges)) as pool:
        futures = [
            pool.submit(
                _run_one_judge,
                engine,
                j,
                prompt_by_judge[j],
                root,
                task["base"],
                config,
                standards,
                scratch,
                tracker,
            )
            for j in judges
        ]
        return [f.result() for f in futures]


def _review_round(
    root: Path,
    host: str,
    task: state.Task,
    config: Config,
    fingerprint: str,
    scratch: Path,
    echo: bool,
) -> Outcome:
    round_ = task["round"] + 1
    max_rounds = _count_max_rounds(task, config)
    try:
        with progress.track(root, round_, max_rounds, config.review.judges, echo=echo) as tracker:
            results = _run_judges(root, host, task, config, round_, max_rounds, scratch, tracker)
    except EngineError as exc:
        return _record_undecided_round(root, task, str(exc), max_rounds)
    findings = [f for r in results for f in r.findings]
    blocking = [f for f in findings if f.blocking]
    failures = [r.failure for r in results if r.failure]
    if not blocking and failures:
        return _record_undecided_round(root, task, "; ".join(failures), max_rounds)
    # A round with at least one evidenced blocking finding is decided even if another judge failed to run.
    reply_files = [
        str(
            state.write_report(
                root, f"reports/round-{round_}.{r.judge}.md", report.bound_reply(r.reply)
            )
        )
        for r in results
        if not r.failure
    ]
    task.update(round=round_, undecided_streak=0)
    task["scores"].append(len(blocking))
    entry = {
        "kind": "round",
        "round": round_,
        "score": len(blocking),
        "fingerprint": fingerprint,
        "findings": [f.to_dict() for f in findings],
    }
    state.append_round(root, entry)
    if not blocking:
        task.update(status="passed", passed_fingerprint=fingerprint)
        state.save_task(root, task)
        path = _write_report(
            root,
            f"reports/round-{round_}.md",
            report.render_pass_report(findings, round_, reply_files),
        )
        return Outcome(PASS, "review passed", round_, max_rounds, findings, str(path))
    return _decide_after_block(root, task, config, findings, failures, max_rounds, reply_files)


def _decide_after_block(
    root: Path,
    task: state.Task,
    config: Config,
    findings: list[Finding],
    failures: list[str],
    max_rounds: int,
    reply_files: list[str],
) -> Outcome:
    round_ = task["round"]
    window = state.select_window_rounds(state.read_task_rounds(root), task)
    stalled = (
        len(task["scores"]) >= 3 and task["scores"][-1] >= task["scores"][-3]
    ) or report.find_recurring_title(window) is not None
    note = ""
    if failures:
        note = "Not every judge could run: " + "; ".join(failures)
    escalate_why = "stalled" if stalled else ""
    if not stalled and round_ >= max_rounds:
        # An extra round only for findings still falling (score = blocking findings, lower is better).
        # "Not stalled" is not enough: a stall needs three scores, so a flat 1, 1 at the cap is not one.
        scores = task["scores"]
        improving = len(scores) >= 2 and scores[-1] < scores[-2]
        if not improving or task["grants"] >= MAX_GRANTS:
            escalate_why = "max_rounds"
    if escalate_why:
        # The note for the human lists this round's report among "all of them are in the reports".
        escalation = state.locate_state_dir(root) / "ESCALATION.md"
        reason = report.render_block_reason(
            findings, round_, max_rounds, note, reply_files, escalation_path=str(escalation)
        )
        _write_report(root, f"reports/round-{round_}.md", reason)
        return _escalate(root, task, escalate_why, [f for f in findings if f.blocking], max_rounds)
    if round_ >= max_rounds:
        task["grants"] += 1
        max_rounds += 1
        note = f"Round cap reached but findings are still falling: one more round granted. {note}".strip()
    state.save_task(root, task)
    reason = report.render_block_reason(findings, round_, max_rounds, note, reply_files)
    path = _write_report(root, f"reports/round-{round_}.md", reason)
    return Outcome(BLOCK, reason, round_, max_rounds, findings, str(path))


def _write_report(root: Path, name: str, text: str) -> Path:
    """Write a report file for the human, ending with when it was written (UTC)."""
    return state.write_report(root, name, f"{text.rstrip()}\n\nWritten {state.format_now_utc()}.\n")


def is_gate_enabled(root: Path) -> bool:
    """Return whether a review would run here (a pinned task, `.review-loop/`, or enforce = always)."""
    task = state.load_task(root)
    return _is_enabled(root, load_effective_config(root, task), task)


def describe_task(root: Path) -> dict[str, Any] | None:
    """Return the pinned task with the names of its pinned files instead of their text, or None."""
    task = state.load_task(root)
    if task is None:
        return None
    return {k: sorted(v) if k == "pinned" else v for k, v in task.items()}
