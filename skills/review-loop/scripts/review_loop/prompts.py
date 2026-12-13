"""Render the judge prompts from the templates in `references/judges/`.

The templates are ported from the factory's `_review.py` (`_JUDGES`, `_qa_prompt`) with the Flyte,
cluster, browser, contract and arbiter parts removed. This module only fills them in; the wording lives
in the .md files so it can be read and edited without touching code.
"""

from __future__ import annotations

from pathlib import Path
from string import Template
from typing import Any

from . import gitwork
from .findings import KIND_FINDING
from .report import render_amendments
from .standards import Resolved, render_for_judge
from .textio import read_text

JUDGES_DIR = Path(__file__).resolve().parents[2] / "references" / "judges"
# Same caps as the factory's review ledger: the newest rounds win when the budget runs out.
LEDGER_ITEM_CHARS = 1500
LEDGER_CHARS = 9000
NO_FINDINGS = "(no findings)"


class PromptError(Exception):
    """A judge has no template."""


def _read_template(name: str) -> str:
    path = JUDGES_DIR / name
    return read_text(path, PromptError)


def render_finding_format(judge: str) -> str:
    """Return the finding-format instructions for `judge` (craft has its own, shorter form)."""
    sections: dict[str, str] = {}
    name = ""
    for line in _read_template("finding-format.md").splitlines(keepends=True):
        if line.startswith("<!-- section: "):
            name = line.split(": ", 1)[1].split(" ")[0]
            sections[name] = ""
        else:
            sections[name] += line
    return sections["craft" if judge == "craft" else "qa"].strip() + "\n\n"


def _render_standards_section(judge: str, standards: Resolved) -> str:
    # Craft grades every active rule; the others only the MUST rules, so a style opinion cannot fail them.
    rules = standards.rules if judge == "craft" else standards.select_must()
    if not rules:
        return ""
    # The example cites a rule from this set: a fixed ID would name a rule the user may have replaced.
    example = f"`rule: {rules[0].key}`"
    how = (
        f"Cite rule IDs ({example}) with the file and line the finding applies to. A craft finding "
        "blocks only when it cites a MUST rule and has evidence; SHOULD findings are non-blocking."
        if judge == "craft"
        else "These MUST rules are the only standards you enforce; do not grade style. Cite the rule ID "
        f"({example}) when a finding breaks one."
    )
    return f"## Applicable standards\n\n{how}\n\n{render_for_judge(rules)}\n\n"


def _is_finding(f: dict[str, Any]) -> bool:
    # Notes, design conflicts and unverified claims are for the human; judges see only findings. Ledger
    # entries written before `kind` existed are findings.
    return bool(f.get("kind", KIND_FINDING) == KIND_FINDING)


def _render_finding_text(entry: dict[str, Any], judge: str) -> str:
    parts = []
    for f in entry.get("findings", []):
        if f["judge"] != judge or not _is_finding(f):
            continue
        kind = "blocking" if f["blocking"] else "non-blocking"
        parts.append(
            f"FINDING ({kind}): {f['title']}\nBreaks: {f['breaks']}\nEvidence: {f['evidence']}"
        )
    return "\n\n".join(parts) or NO_FINDINGS


def _render_prior_section(ledger: list[dict[str, Any]], judge: str, round_: int) -> str:
    entry = next((e for e in ledger if e["round"] == round_ - 1), None)
    if round_ <= 1 or entry is None or _render_finding_text(entry, judge) == NO_FINDINGS:
        return ""
    return (
        f"\n## Your findings from round {round_ - 1}\n\n"
        "You (this concern's reviewer) reported these last round. Check each first and say whether it is "
        "fixed and how you checked. A blocking finding that is not fixed is still blocking; non-blocking "
        "ones stay non-blocking. This list is where you start, not the limit of your review: then review "
        f"your whole concern as if fresh.\n\n{_render_finding_text(entry, judge)}\n"
    )


def render_earlier_requirements(ledger: list[dict[str, Any]], judge: str, round_: int) -> str:
    """Return earlier rounds' findings from every judge, minus this judge's last round (shown separately).

    Newest first, so a cap drops the oldest rounds rather than the ones being fixed now.
    """
    parts: list[str] = []
    used = 0
    for entry in sorted(ledger, key=lambda e: e["round"], reverse=True):
        for who in sorted({f["judge"] for f in entry.get("findings", []) if _is_finding(f)}):
            if entry["round"] >= round_ or (entry["round"] == round_ - 1 and who == judge):
                continue
            text = _render_finding_text(entry, who)
            # Head and tail: the blocking finding is at the start of a report, the rest at its end.
            if len(text) > LEDGER_ITEM_CHARS:
                text = text[: LEDGER_ITEM_CHARS - 300] + "\n[...]\n" + text[-300:]
            item = f"### Round {entry['round']}, {who} reviewer\n\n{text}"
            if used + len(item) > LEDGER_CHARS:
                parts.append("(older rounds omitted)")
                return "\n\n".join(parts)
            parts.append(item)
            used += len(item)
    if not parts:
        return ""
    return (
        "\n## What earlier reviewers required (every concern)\n\n"
        "The author was told to make these changes. If something you would fail is the direct consequence "
        "of one of them -- fixing it means undoing what an earlier reviewer required -- do not fail on it: "
        "list it under a heading `DESIGN CONFLICT:` (one line each: the earlier requirement, your "
        "objection, the trade-off). The human sees those. A defect in *how* a requirement was implemented, "
        "fixable without undoing it, is an ordinary finding.\n\n" + "\n\n".join(parts) + "\n"
    )


def _render_criteria(original: str, amendments: list[dict[str, Any]]) -> str:
    if not amendments:
        return original.strip()
    return f"**Original criteria, as pinned (amended since: see below):**\n\n{original.strip()}"


def _render_amendments_section(amendments: list[dict[str, Any]]) -> str:
    if not amendments:
        return ""
    return (
        "### Amendments since the pin\n\n"
        "The criteria above are the original. The author has amended them (or the repo config, brief or "
        "standards) since, as shown below, oldest first, each with the reason they gave. Judge against the "
        "original, except where an amendment changes it and its reason justifies the change. An amendment "
        "that narrows scope in the author's favour is suspect: unless its reason shows the original was "
        f"wrong, judge against the original there, and say so.\n\n{render_amendments(amendments)}"
    )


# Above this many paths the prompt lists the first ones and says how to list the rest: a change that
# adds thousands of files must not make the prompt unbounded (the model's context).
MAX_LISTED_PATHS = 200


def summarize_diff(root: Path, base: str, changed: list[str]) -> str:
    """Return the base sha, the changed files and `git diff --stat`, as the prompt shows them."""
    stat = gitwork.run_git(
        root, "diff", "--stat", "--no-ext-diff", "--no-textconv", base, private_index=True
    ).stdout.strip()
    total = len(changed)
    files = "\n".join(f"- {p}" for p in changed[:MAX_LISTED_PATHS]) or "(none)"
    if total > MAX_LISTED_PATHS:
        files += (
            f"\n\n{total} files changed in total; the first {MAX_LISTED_PATHS} are listed. "
            f"List the rest with `git diff --name-only {base}` (new untracked files: "
            "`git ls-files --others --exclude-standard`)."
        )
        stat_lines = stat.splitlines()
        if len(stat_lines) > MAX_LISTED_PATHS:
            stat = "\n".join(stat_lines[:MAX_LISTED_PATHS]) + (
                f"\n... {len(stat_lines) - MAX_LISTED_PATHS} more lines; run `git diff --stat {base}`"
            )
    return (
        f"Base commit: {base}\n\nChanged files (including untracked):\n{files}\n\n```\n{stat}\n```"
    )


def render_prompt(
    judge: str,
    *,
    round_: int,
    max_rounds: int,
    base: str,
    original_criteria: str,
    amendments: list[dict[str, Any]],
    brief: str,
    standards: Resolved,
    diff: str,
    gate_note: str,
    ledger: list[dict[str, Any]],
) -> str:
    """Return the full prompt one judge is given.

    The criteria shown are the ones pinned before the work started, with each amendment's diff and reason
    after them: judging against the amended text alone would let the author narrow their own review.
    """
    brief_section = (
        "## What was asked for\n\nThis is the authority: the author cannot change it.\n\n"
        + brief.strip()
        + "\n\n"
        if brief.strip()
        else ""
    )
    return Template(_read_template("judge.md")).safe_substitute(
        judge=judge,
        round=round_,
        max_rounds=max_rounds,
        persona=_read_template("persona.md").strip(),
        concern=_read_template(f"{judge}.md").strip(),
        standards=_render_standards_section(judge, standards),
        finding_format=render_finding_format(judge),
        brief_section=brief_section,
        criteria=_render_criteria(original_criteria, amendments),
        amendments=_render_amendments_section(amendments),
        base=base,
        diff_summary=diff,
        gate=gate_note,
        prior=_render_prior_section(ledger, judge, round_),
        earlier=render_earlier_requirements(ledger, judge, round_),
    )
