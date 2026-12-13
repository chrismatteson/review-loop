"""Host adapters: read a host's Stop payload, run the review, print the host's answer.

Every stop allowed without a passing review is said out loud: `loop.allow_unreviewed` records it in the
ledger and the host shows it to the human (`systemMessage` on Claude and Codex, stderr on Antigravity).
So is a pass or an escalation of a task amended since its pin, or where a judge raised a design conflict
or a claim it could not verify (`Outcome.note`). Only a stop review-loop has no business with (not opted
in, nothing changed) and a pass with nothing to tell (no amendment, no such report from a judge) get a
silent `{}`.

A stop must never brick the agent, so a review that fails on its environment (git, engine, state I/O,
corrupt state) allows the stop that way. A file the agent can fix (config, standards, judge prompts)
blocks with the error instead (`loop.run_review`). A bug is not swallowed: it crashes the hook loudly
(exit 1), which Claude Code documents as a non-blocking error.
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from typing import Any, assert_never

from . import gitwork, procs, state
from .engines import REVIEWER_ENV, EngineError
from .gitwork import GitError
from .loop import (
    Kind,
    Outcome,
    allow_unreviewed,
    run_review,
)
from .state import StateError

# Environment failures: the stop is allowed unreviewed. OSError is state or repo I/O; StateError a
# state file that is not what review-loop wrote. Anything else is a bug and crashes the hook.
_ENVIRONMENT = (GitError, EngineError, StateError, OSError)


def _parse_payload(stdin_text: str) -> dict[str, Any]:
    """Return the host's payload, or {} (review the current directory) when it is not a JSON object."""
    if not stdin_text.strip():
        return {}
    try:
        payload = json.loads(stdin_text)
    except (json.JSONDecodeError, RecursionError):  # RecursionError: nested too deeply to decode
        payload = None
    if not isinstance(payload, dict):
        print(
            "review-loop: hook input is not a JSON object; using the current directory",
            file=sys.stderr,
        )
        return {}
    return payload


def _coerce_text(value: Any) -> str:
    return value if isinstance(value, str) else ""


def _read_payload_fields(host: str, payload: dict[str, Any]) -> tuple[str, str, bool]:
    """Return (working directory, session id, whether this stop is already a continuation).

    A field of the wrong type counts as absent: the payload is the host's, not ours to trust.
    """
    if host == "antigravity":
        paths = payload.get("workspacePaths")
        first = (
            next((p for p in paths if isinstance(p, str)), "") if isinstance(paths, list) else ""
        )
        return (
            _coerce_text(payload.get("cwd")) or first,
            _coerce_text(payload.get("conversationId")),
            payload.get("continuationActive") is True,
        )
    return (
        _coerce_text(payload.get("cwd")),
        _coerce_text(payload.get("session_id")),
        payload.get("stop_hook_active") is True,
    )


def render_hook_output(host: str, outcome: Outcome) -> dict[str, Any]:
    """Return the JSON the host expects on stdout for `outcome`.

    `outcome.note` is for the human: on Claude and Codex it goes in `systemMessage`, which the agent
    does not act on, so a pass with a note is `{"systemMessage": note}`, not `{}`. Antigravity has no
    such field; `handle_hook` writes the note to stderr.
    """
    match outcome.kind:
        case Kind.BLOCK:
            if host == "antigravity":
                return {"decision": "continue", "reason": outcome.reason}
            return {"decision": "block", "reason": outcome.reason}
        case Kind.ESCALATE:
            if host == "antigravity":
                return {}  # Antigravity has no message field: handle_hook writes it to stderr
            summary = _take_first_lines(outcome.reason)
            message = f"review-loop escalated to you. Report: {outcome.report_path}\n\n{summary}"
            return {"systemMessage": f"{message}\n\n{outcome.note}" if outcome.note else message}
        case Kind.UNREVIEWED:
            if host == "antigravity":
                return {}
            return {"systemMessage": outcome.reason}
        case Kind.PASS:
            # A pass can carry a note for the human: amendments and the judges' notes
            # (`loop._attach_human_note`).
            return {"systemMessage": outcome.note} if outcome.note and host != "antigravity" else {}
        case Kind.NOT_APPLICABLE:
            return {}
        case _:
            assert_never(outcome.kind)


def _take_first_lines(text: str, count: int = 12) -> str:
    return "\n".join(text.splitlines()[:count])


def _notify_on_stderr(host: str, outcome: Outcome) -> None:
    if host != "antigravity":
        return
    if outcome.kind == Kind.ESCALATE:
        print(f"review-loop escalated to you. Report: {outcome.report_path}", file=sys.stderr)
    elif outcome.kind == Kind.UNREVIEWED:
        print(outcome.reason, file=sys.stderr)
    if outcome.note:
        print(outcome.note, file=sys.stderr)


LAST_PAYLOAD = "last-stop-payload.json"
# Free text the agent or the user wrote. The documented Stop payloads carry one such field,
# `last_assistant_message`; the others are what hooks call message text in other events, so a host that
# adds one to Stop does not have it kept either.
_FREE_TEXT_FIELDS = ("last_assistant_message", "lastAssistantMessage", "message", "prompt")


def _record_payload(root: Path, payload: dict[str, Any]) -> None:
    """Keep the host's last Stop payload in the repo's state dir, for debugging a host's hook input.

    Only where state already exists (the repo was pinned), so repos that never opted in get no files.
    Free-text fields are replaced by their length: judges can read the state dir (it holds their
    snapshots), and what the agent last said is not theirs to see.
    """
    state_dir = state.locate_state_dir(root)
    if not state_dir.is_dir():
        return
    kept = {
        key: _omit(value) if key in _FREE_TEXT_FIELDS and value is not None else value
        for key, value in payload.items()
    }
    state.write_atomic(state_dir / LAST_PAYLOAD, json.dumps(kept))


def _omit(value: Any) -> str:
    text = value if isinstance(value, str) else json.dumps(value)
    return f"<omitted: {len(text)} chars>"


def handle_hook(host: str, stdin_text: str) -> str:
    """Return the stdout text for one Stop hook call.

    Raises only on a bug: every environment failure in `_ENVIRONMENT` allows the stop unreviewed.
    """
    if os.environ.get(REVIEWER_ENV):
        return "{}"
    root: Path | None = None
    try:
        host_payload = _parse_payload(stdin_text)
        cwd, session_id, active = _read_payload_fields(host, host_payload)
        root = gitwork.find_repo_root(Path(cwd or "."))
        if root is None:
            return "{}"
        _record_payload(root, host_payload)
        outcome = run_review(root, host, session_id=session_id, stop_hook_active=active)
    except _ENVIRONMENT as exc:
        print(f"review-loop: review failed, allowing stop (unreviewed): {exc!r}", file=sys.stderr)
        outcome = allow_unreviewed(root, "environment", repr(exc))
    except procs.Halted as exc:  # a signal outside `run_review`, which handles its own
        outcome = allow_unreviewed(root, exc.why, str(exc))
    _notify_on_stderr(host, outcome)
    return json.dumps(render_hook_output(host, outcome))
