"""Render what the agent and the human read: the block reason, the escalation report, a recommendation."""

from __future__ import annotations

import re
from typing import Any

from .findings import (
    KIND_DESIGN_CONFLICT,
    KIND_FINDING,
    KIND_UNEVIDENCED_FAIL,
    KIND_UNVERIFIED,
    Finding,
)
from .state import select_window_rounds

# One line, near the top: the hook's `systemMessage` shows only the report's first lines (hooks.py).
RESUME_INSTRUCTION = (
    "Once you have decided, run `review-loop resume` (after `review-loop pin --amend --reason ...` "
    "if the criteria or config changed); until then every stop is allowed and recorded as escalated."
)


def _number_findings(findings: list[Finding]) -> str:
    items = []
    for i, f in enumerate(findings, 1):
        rules = f" [{', '.join(f.rule_ids)}]" if f.rule_ids else ""
        items.append(
            f"{i}. [{f.judge}] {f.title}{rules}\n   Breaks: {f.breaks or '-'}\n"
            f"   Evidence: {f.evidence.replace(chr(10), chr(10) + '   ')}"
        )
    return "\n\n".join(items)


# What each kind of advisory is called in a report, in the order they are listed. Ordinary findings the
# judge marked non-blocking and plain `NON-BLOCKING:` lines share the last group.
_GROUP_HEADINGS = (
    (
        KIND_DESIGN_CONFLICT,
        "Design conflicts (a judge objects to what an earlier round required; for the human)",
    ),
    (KIND_UNVERIFIED, "Not verifiable from the review copy (commit evidence a judge can check)"),
    (KIND_UNEVIDENCED_FAIL, "A judge said FAIL without an evidenced finding (it did not block)"),
)


def _list_findings(findings: list[Finding]) -> str:
    return "\n".join(f"- [{f.judge}] {f.title}" for f in findings)


def _render_advisory_groups(
    advisory: list[Finding], plain_heading: str, none_text: str = ""
) -> str:
    """Return the advisories under one labelled heading per kind, `plain_heading` for the ordinary ones."""
    blocks = []
    for kind, heading in _GROUP_HEADINGS:
        items = [f for f in advisory if f.kind == kind]
        if items:
            blocks.append(f"{heading}:\n{_list_findings(items)}")
    plain = [f for f in advisory if f.kind not in {k for k, _ in _GROUP_HEADINGS}]
    if plain or none_text:
        blocks.append(f"{plain_heading}:\n{_list_findings(plain) or none_text}")
    return "\n\n".join(blocks)


def _render_reply_files(reply_files: list[str]) -> str:
    return "The judges' full replies: " + ", ".join(reply_files) if reply_files else ""


def render_block_reason(
    findings: list[Finding],
    round_: int,
    max_rounds: int,
    note: str = "",
    reply_files: list[str] | None = None,
    escalation_path: str = "",
) -> str:
    """Return the reason text a block gives the agent: the blocking findings, then what to do.

    With `escalation_path` the round ended in an escalation, so it points there instead of asking for fixes.
    """
    blocking = [f for f in findings if f.blocking]
    advisory = [f for f in findings if not f.blocking]
    text = f"review-loop review, round {round_} of {max_rounds}: {len(blocking)} blocking finding(s).\n\n"
    text += _number_findings(blocking)
    for block in (
        _render_advisory_groups(advisory, "Non-blocking (no need to act)"),
        note,
        _render_reply_files(reply_files or []),
    ):
        if block:
            text += f"\n\n{block}"
    if escalation_path:
        return text + f"\n\nThe loop escalated; see {escalation_path}."
    return text + "\n\nFix these, then stop again."


def render_pass_report(
    findings: list[Finding], round_: int, reply_files: list[str] | None = None
) -> str:
    """Return the report for a passing round: what the judges left besides blocking findings."""
    groups = _render_advisory_groups(findings, "Non-blocking notes", "(none)")
    replies = _render_reply_files(reply_files or [])
    return f"review-loop review passed in round {round_}.\n\n{groups}\n" + (
        f"\n{replies}\n" if replies else ""
    )


# The note for the human is read at a glance in a host's message line: bounded, with the rest in the
# reports.
MAX_NOTE_ITEMS = 10
MAX_NOTE_ITEM_CHARS = 300


def _cut(text: str) -> str:
    text = " ".join(text.split())
    return text if len(text) <= MAX_NOTE_ITEM_CHARS else text[: MAX_NOTE_ITEM_CHARS - 3] + "..."


def render_judge_notes(rounds: list[dict[str, Any]], reports_dir: str = "") -> str:
    """Return what the judges reported for the human, or "" when they reported none of it.

    Design conflicts come from every decided round of the task, once each (a conflict a judge raised in a
    blocked round and did not repeat in the passing one still matters), unverified claims and FAILs
    without evidence from the last decided round only. Each group is bounded; the rest is in the reports.
    """
    decided = [r for r in rounds if r.get("kind") == "round"]
    if not decided:
        return ""

    def collect(kind: str, entries: list[dict[str, Any]]) -> list[tuple[int, str, str]]:
        seen: set[tuple[str, str]] = set()
        items = []
        for entry in entries:
            for f in entry["findings"]:
                key = (f["judge"], _normalize(f["title"]))
                if f.get("kind", KIND_FINDING) == kind and key not in seen:
                    seen.add(key)
                    items.append((entry["round"], f["judge"], f["title"]))
        return items

    headings = dict(_GROUP_HEADINGS)
    groups = [
        (headings[KIND_DESIGN_CONFLICT], collect(KIND_DESIGN_CONFLICT, decided)),
        (headings[KIND_UNVERIFIED], collect(KIND_UNVERIFIED, decided[-1:])),
        (headings[KIND_UNEVIDENCED_FAIL], collect(KIND_UNEVIDENCED_FAIL, decided[-1:])),
    ]
    blocks: list[str] = []
    shown: set[tuple[int, str]] = set()
    for heading, items in groups:
        if not items:
            continue
        lines = [
            f"- [{judge}] {_cut(title)} (round {round_})"
            for round_, judge, title in items[:MAX_NOTE_ITEMS]
        ]
        shown.update((round_, judge) for round_, judge, _ in items[:MAX_NOTE_ITEMS])
        if len(items) > MAX_NOTE_ITEMS:
            lines.append(
                f"... and {len(items) - MAX_NOTE_ITEMS} more (all of them are in the reports)"
            )
        blocks.append(f"{heading}:\n" + "\n".join(lines))
    if not blocks:
        return ""
    where = f"{reports_dir}/" if reports_dir else ""
    files = [f"{where}round-{r}.md" for r in sorted({r for r, _ in shown})]
    files += [f"{where}round-{r}.{j}.md" for r, j in sorted(shown)]
    return "review-loop: the judges reported this for you (it did not block the review):\n\n" + (
        "\n\n".join(blocks) + "\n\nReports: " + ", ".join(files)
    )


def render_gate_reason(findings: list[Finding], bounces: int, cap: int) -> str:
    """Return the block reason for a pre-review gate failure (no judge ran, no round was spent)."""
    return (
        f"review-loop gate failed before review (bounce {bounces} of {cap}; no review round spent):\n\n"
        f"{_number_findings(findings)}\n\nFix these, then stop again."
    )


def render_undecided_reason(why: str, streak: int, cap: int) -> str:
    """Return the block reason when the review itself could not run."""
    return (
        f"review could not run: {why}\n\nThis does not count as a round (attempt {streak} of {cap} before "
        "escalation). Stop again to retry."
    )


REPLY_LIMIT = 30000
REPLY_HEAD = 26000
REPLY_TAIL = 4000


def bound_reply(text: str) -> str:
    """Return a judge's reply, shortened to its head and tail when unusually large."""
    # The opening findings and the closing verdict are what matter, as in the factory's `_review_report`.
    if len(text) <= REPLY_LIMIT:
        return text
    return text[:REPLY_HEAD] + "\n\n[Report shortened]\n\n" + text[-REPLY_TAIL:]


def _normalize(title: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", title.lower()).strip()


def find_recurring_title(rounds: list[dict[str, Any]], window: int = 3) -> str | None:
    """Return a blocking finding title present in each of the last `window` decided rounds, else None."""
    recent = [r for r in rounds if r.get("kind") == "round"][-window:]
    if len(recent) < window:
        return None
    sets = [
        {_normalize(f["title"]): f["title"] for f in r["findings"] if f["blocking"]} for r in recent
    ]
    common = set.intersection(*(set(s) for s in sets))
    return sets[-1][sorted(common)[0]] if common else None


def recommend(why: str, scores: list[int], rounds: list[dict[str, Any]]) -> str:
    """Return the recommendation for the human in an escalation."""
    if why == "undecided":
        return (
            "Fix the reviewer first: check that the engine CLI runs and is logged in, then run "
            "`review-loop resume` (a review of an escalated task only replays this report)."
        )
    if why == "bounces":
        return (
            "The gate or its config keeps failing; read the evidence below, fix the failing check or "
            "the config, and amend the pin (`review-loop pin --amend --reason ...`) if the config was "
            "the cause; then run `review-loop resume`."
        )
    recurring = find_recurring_title(rounds)
    if recurring:
        return (
            f'Decide the conflict: "{recurring}" came back three rounds running. Either the finding is wrong '
            "(amend the criteria with `review-loop pin --amend --reason ...`, "
            "then `review-loop resume`) or the agent cannot fix it."
        )
    if len(scores) >= 2 and scores[-1] > scores[0]:
        return "Split the task: the blocking findings are growing, not shrinking."
    if scores and scores[-1] <= 1:
        return "Accept with caveats if the one remaining finding is tolerable; else fix it by hand."
    return "Review the remaining blocking findings by hand; the agent has stopped converging."


def render_escalation_report(
    why: str,
    task: dict[str, Any],
    rounds: list[dict[str, Any]],
    latest: list[Finding],
    reports_dir: str = "",
) -> str:
    """Return the escalation report: what is failing, the score history, what was tried, a recommendation.

    The recommendation and score history cover the current round window; "what was tried" is every
    decided round of the task.
    """
    scores = list(task.get("scores", []))
    window = select_window_rounds(rounds, task)
    first = window[0]["round"] if window else int(task.get("round_base", 0)) + 1
    tried = [
        f"- round {r['round']}: {', '.join(f['title'] for f in r['findings'] if f['blocking']) or 'passed'}"
        for r in rounds
        if r.get("kind") == "round"
    ]
    failing = _number_findings(latest) if latest else "(nothing blocking in the last attempt)"
    amendments = task.get("amendments", [])
    amended = (
        "\n## Amendments since the pin (criteria and config, oldest first)\n\n"
        f"{render_amendments(amendments)}\n"
        if amendments
        else ""
    )
    judge_notes = render_judge_notes(rounds, reports_dir)
    reasons = {
        "max_rounds": "the round cap was reached",
        "stalled": "blocking findings stopped decreasing",
        "undecided": "the reviewer repeatedly could not run",
        "bounces": "the gate or its config kept failing",
    }
    return (
        f"# review-loop escalation\n\nEscalated because {reasons.get(why, why)}.\n\n"
        f"{RESUME_INSTRUCTION}\n\n"
        f"## Recommendation\n\n{recommend(why, scores, window)}\n\n"
        f"## Still failing\n\n{failing}\n\n"
        f"## Score history (blocking findings per round, rounds {first} onwards)\n\n{scores}\n\n"
        f"## What was tried\n\n{chr(10).join(tried) or '(no decided rounds)'}\n"
        f"{amended}"
        + (f"\n## What the judges reported for you\n\n{judge_notes}\n" if judge_notes else "")
    )


def render_amendments(amendments: list[dict[str, Any]]) -> str:
    """Return each amendment as a heading with its reason and its diff, oldest first."""
    return "\n\n".join(
        f"### Amendment {i}: {a['reason']}\n\n```diff\n{a['diff']}\n```"
        for i, a in enumerate(amendments, 1)
    )
