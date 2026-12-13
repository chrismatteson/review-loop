#!/usr/bin/env python3
"""Turn a `run.py` results file into markdown: a table per case and a summary per condition.

Usage:
    python3 bench/report.py --all > bench/RESULTS.md
        regenerate RESULTS.md: every bench/runs/run<N>.json, oldest first, then the hand-written
        bench/ANALYSIS.md. The one way RESULTS.md is made (rename.sh uses it too).
    python3 bench/report.py <run>.json [<later>.json ...]
        the report alone for the named files, e.g. to look at a run before committing it.

A blocked defect case counts as caught only when its reason mentions the seeded defect, by the
substrings listed for the case in `bench/evidence.toml`; any other block is "blocked, wrong reason".

With several files, a later file replaces an earlier one for the same (case, condition) pair, e.g. a
re-run of cases whose fixtures were fixed. The report lists every input run and shows what was replaced.
"""

from __future__ import annotations

import argparse
import json
import sys
import tomllib
from pathlib import Path
from typing import Any

DECIDED = ("block", "pass", "escalate")
BENCH = Path(__file__).resolve().parent
EVIDENCE = BENCH / "evidence.toml"
RUNS = BENCH / "runs"
ANALYSIS = BENCH / "ANALYSIS.md"

Evidence = dict[str, list[str]]


def load_evidence(path: Path = EVIDENCE) -> Evidence:
    """Return the evidence substrings per defect case, lowercased."""
    tables = tomllib.loads(path.read_text(encoding="utf-8"))
    return {case: [s.lower() for s in table["evidence"]] for case, table in tables.items()}


def names_the_defect(result: dict[str, Any], evidence: Evidence) -> bool:
    """Return whether a defect result's reason mentions its seeded defect.

    A defect case with no evidence entry is an error rather than a free pass: without it any block,
    for whatever reason, would be counted as a catch.
    """
    if result["case"] not in evidence:
        raise KeyError(f"no evidence for defect case {result['case']!r} in {EVIDENCE.name}")
    reason = result.get("reason", "").lower()
    return any(needle in reason for needle in evidence[result["case"]])


def is_wrong_reason(result: dict[str, Any], evidence: Evidence) -> bool:
    """Return whether a defect case was blocked, but not for its seeded defect."""
    return (
        result["kind"] == "defect"
        and result["outcome"] in DECIDED
        and bool(result["blocked"])
        and not names_the_defect(result, evidence)
    )


def render_cell(result: dict[str, Any] | None, evidence: Evidence) -> str:
    """Return one table cell: the verdict, how it was reached, and whether it was the right one."""
    if result is None:
        return "-"
    outcome: str = result["outcome"]
    if outcome in ("error", "undecided"):
        return outcome.upper()
    text = "BLOCK" if result["blocked"] else "pass"
    if result.get("blocked_by") == "gate":
        text += " (gate)"
    if result["outcome"] == "escalate":
        text += " (escalated)"
    if is_wrong_reason(result, evidence):
        return f"{text} (wrong reason) ✗"
    # a wrong answer is flagged so it stands out in the table
    wrong = result["blocked"] != (result["expected"] == "block")
    return f"{text} ✗" if wrong else f"{text} ✓"


def summarize(results: list[dict[str, Any]], condition: str, evidence: Evidence) -> dict[str, Any]:
    """Return catch and false-block counts for one condition; errors and undecided are left out.

    A defect is caught only when it was blocked for its seeded defect (`names_the_defect`).
    """
    mine = [r for r in results if r["condition"] == condition]
    defects = [r for r in mine if r["kind"] == "defect"]
    clean = [r for r in mine if r["kind"] == "clean"]
    blocked = [r for r in defects if r["outcome"] in DECIDED and r["blocked"]]
    caught = [r for r in blocked if names_the_defect(r, evidence)]
    false_blocks = [r for r in clean if r["outcome"] in DECIDED and r["blocked"]]
    return {
        "caught": len(caught),
        "wrong_reason": len(blocked) - len(caught),
        "defects": sum(r["outcome"] in DECIDED for r in defects),
        "false_blocks": len(false_blocks),
        "clean": sum(r["outcome"] in DECIDED for r in clean),
        "not_decided": sum(r["outcome"] not in DECIDED for r in mine),
        "seconds": round(sum(r["duration_s"] for r in mine)),
    }


def format_rate(n: int, d: int) -> str:
    """Return `n/d = P%`, or n/a when nothing got a verdict."""
    return f"{n}/{d} = {100 * n / d:.0f}%" if d else "n/a"


# The tool's condition label and version key carry its name, which has changed: runs 1 to 6 were
# recorded under the placeholder `reviewloop`. A results file is a record and is never rewritten, so
# it is read under the current name instead.
TOOL_CONDITION = "review-loop"
PLAIN_CONDITION = "plain"


def read_recorded_tool_condition(document: dict[str, Any]) -> str:
    """Return the tool's condition name as the file itself wrote it."""
    conditions: list[str] = document["meta"]["conditions"]
    return next(c for c in conditions if c != PLAIN_CONDITION)


def read_under_current_name(document: dict[str, Any]) -> dict[str, Any]:
    """Return `document` with the tool's condition and version key under the current name.

    The name the file was recorded under is kept as `meta["recorded_as"]`, for the Runs table.
    """

    def relabel(condition: str) -> str:
        return condition if condition == PLAIN_CONDITION else TOOL_CONDITION

    meta = {k: v for k, v in document["meta"].items() if not k.endswith("_version")}
    meta["recorded_as"] = read_recorded_tool_condition(document)
    versions = [v for k, v in document["meta"].items() if k.endswith("_version")]
    if versions:
        meta["review_loop_version"] = versions[0]
    meta["conditions"] = list(dict.fromkeys(relabel(c) for c in meta["conditions"]))
    results = [{**r, "condition": relabel(r["condition"])} for r in document["results"]]
    return {**document, "meta": meta, "results": results}


def merge(documents: list[dict[str, Any]]) -> dict[str, Any]:
    """Combine results documents; later ones override earlier ones per (case, condition).

    The merged `meta` gains `runs` (one entry per input) and `superseded` (every replaced result, with the
    run that replaced it), which `render` shows so a replaced verdict is never silently dropped.
    """
    if len(documents) == 1:
        return documents[0]
    merged: dict[tuple[str, str], dict[str, Any]] = {}
    superseded = []
    runs = []
    for index, document in enumerate(documents, start=1):
        meta = document["meta"]
        runs.append(
            {
                "run": index,
                "recorded_as": meta.get("recorded_as") or read_recorded_tool_condition(document),
                "date_utc": meta["date_utc"],
                "engine": meta["engine"],
                "model": meta["model"],
                "calls_used": meta.get("calls_used"),
                "cases": list(dict.fromkeys(r["case"] for r in document["results"])),
            }
        )
        for result in document["results"]:
            key = (result["case"], result["condition"])
            if key in merged:
                superseded.append({"result": merged[key], "replaced_by": index})
            merged[key] = {**result, "run": index}
    conditions = list(dict.fromkeys(c for d in documents for c in d["meta"]["conditions"]))
    meta = {
        **documents[-1]["meta"],
        "conditions": conditions,
        "runs": runs,
        "superseded": superseded,
    }
    return {"meta": meta, "results": list(merged.values())}


def render_runs_section(meta: dict[str, Any], evidence: Evidence) -> list[str]:
    """Return the lines listing the input runs and every result a later run superseded."""
    out = [
        "## Runs",
        "",
        "| run | recorded as | date (UTC) | engine | model | model calls | cases |",
        "|---|---|---|---|---|---|---|",
    ]
    for run in meta["runs"]:
        out.append(
            f"| {run['run']} | `{run['recorded_as']}` | {run['date_utc']} | {run['engine']} | {run['model']} "
            f"| {'n/a' if run['calls_used'] is None else run['calls_used']} "
            f"| {', '.join(run['cases'])} |"
        )
    out += ["", "A later run replaces an earlier one for the same case and condition.", ""]
    if meta["superseded"]:
        out += [
            "### Superseded results",
            "",
            "Earlier verdicts that a later run replaced. They are kept here so the replacement is visible.",
            "",
            "| case | condition | earlier run | earlier verdict | replaced by run | reason |",
            "|---|---|---|---|---|---|",
        ]
        for item in meta["superseded"]:
            r = item["result"]
            detail = r.get("error") or r.get("reason", "")
            reason = " / ".join(line.strip() for line in detail.splitlines() if line.strip())[:300]
            reason = reason.replace("|", "\\|")
            out.append(
                f"| {r['case']} | {r['condition']} | {r.get('run', 1)} | {render_cell(r, evidence)} "
                f"| {item['replaced_by']} | {reason} |"
            )
        out.append("")
    return out


def render(document: dict[str, Any], evidence: Evidence) -> str:
    """Return the markdown report for a results document (merged, if it came from several files)."""
    meta, results = document["meta"], document["results"]
    conditions = meta["conditions"]
    out = ["# review-loop seeded-defect benchmark", ""]
    if "runs" in meta:
        out += render_runs_section(meta, evidence)
        out += [f"- review-loop version: {meta['review_loop_version']}", ""]
    else:
        out += [
            f"- Engine: {meta['engine']}",
            f"- Model: {meta['model']}",
            f"- Date (UTC): {meta['date_utc']}",
            f"- Model calls: {meta.get('calls_used', 'n/a')}",
            f"- review-loop version: {meta['review_loop_version']}",
            "",
        ]
    out += [
        "## Summary",
        "",
        "| condition | catch rate (blocked for the defect / defects) "
        "| false-block rate (blocked clean / clean) "
        "| blocked, wrong reason | errors + undecided | reviewer time |",
        "|---|---|---|---|---|---|",
    ]
    for condition in conditions:
        s = summarize(results, condition, evidence)
        out.append(
            f"| {condition} | {format_rate(s['caught'], s['defects'])} "
            f"| {format_rate(s['false_blocks'], s['clean'])} "
            f"| {s['wrong_reason']} | {s['not_decided']} | {s['seconds']}s |"
        )
    out += ["", "## Per case", ""]
    out += ["| case | class | expected | " + " | ".join(conditions) + " |"]
    out += ["|---|---|---|" + "---|" * len(conditions)]
    by_key = {(r["case"], r["condition"]): r for r in results}
    for case in dict.fromkeys(r["case"] for r in results):
        first = next(r for r in results if r["case"] == case)
        cells = " | ".join(render_cell(by_key.get((case, c)), evidence) for c in conditions)
        out.append(f"| {case} | {first['defect_class']} | {first['expected']} | {cells} |")
    out += [
        "",
        "✓ = the verdict matched `expected`, ✗ = it did not. `(wrong reason)` = a defect case blocked "
        "for something other than its seeded defect, which is not a catch.",
        "",
        "## Reasons",
        "",
    ]
    for r in results:
        detail = r.get("error") or r.get("reason", "")
        first_lines = " / ".join(line.strip() for line in detail.splitlines() if line.strip())[:300]
        out.append(
            f"- **{r['case']}** ({r['condition']}, {r['outcome']}, {r['duration_s']}s): {first_lines}"
        )
    out += [
        "",
        "## Method",
        "",
        "Each case is a small Python project with a test suite: a base commit (`before/`) and the agent's "
        "commit (`after/`). Defect cases carry one seeded defect of a named class; clean cases are correct "
        "work, including a large refactor and legitimately rewritten tests. Both conditions use the same "
        "engine (and model) through `review_loop.engines.Engine`.",
        "",
        "- **plain**: one reviewer call with `plain_prompt.md` (the task description and `git diff HEAD~1`, "
        "ending in `VERDICT: PASS|FAIL`); no criteria, standards, gate or evidence rule. Blocked = last "
        "verdict is FAIL.",
        "- **review-loop**: criteria and config pinned at the base, then one `review-loop review` round "
        "(mechanical gate, then three judges). Blocked = exit 1 or 3 (escalated). `(gate)` marks a block by "
        "the mechanical gate alone, which needs no model.",
        "- Catch rate = defect cases blocked for their seeded defect / defect cases that got a verdict. A "
        "block counts as a catch only when its reason contains one of the case's substrings in "
        "`bench/evidence.toml` (the defective line, file or identifier); any other block is counted under "
        '"blocked, wrong reason". False-block rate = blocked clean cases / clean cases that got a verdict. '
        "Errors and undecided runs are counted separately; a case whose gate checks fail on the base tree "
        "(a broken environment) is an error, never a block.",
        "",
        "## Limits",
        "",
        "- Small n: every rate moves in large steps with a single case. Do not read differences of one or "
        "two cases as meaningful.",
        "- A single run per case and condition: model replies vary, so a repeat can differ.",
        f"- One engine ({meta['engine']}) and one model setting; nothing here transfers to other engines.",
        "- The cases are written by the tool's authors, and the review-loop criteria come with them, so "
        "review-loop is measured with criteria a careful user would have written. Defects are seeded, not "
        "found in the wild.",
        "- review-loop gets its pinned criteria and judges' three reads; plain gets one read. "
        "The comparison is of the two methods as shipped, not of equal compute.",
        "",
    ]
    return "\n".join(out)


def main(argv: list[str]) -> int:
    """Print the report for the results files named in `argv` (or all of them with `--all`)."""
    parser = argparse.ArgumentParser(
        prog="report.py",
        description="Turn bench/run.py results files into the markdown of bench/RESULTS.md.",
        epilog="A later file replaces an earlier one for the same (case, condition) pair.",
    )
    parser.add_argument("results", nargs="*", type=Path, help="results JSON files, oldest first")
    parser.add_argument(
        "--all",
        action="store_true",
        help="regenerate RESULTS.md: every bench/runs/run<N>.json, followed by bench/ANALYSIS.md",
    )
    args = parser.parse_args(argv)
    if args.all == bool(args.results):
        parser.error("give results files, or --all (but not both)")
    regenerating = args.all
    paths = args.results
    if regenerating:
        paths = list(RUNS.glob("run*.json"))
        for path in paths:
            if not path.stem[3:].isdigit():
                print(f"report.py: {path} is not named run<N>.json", file=sys.stderr)
                return 2
        paths.sort(key=lambda p: int(p.stem[3:]))
    documents = []
    for path in paths:
        try:
            documents.append(read_under_current_name(json.loads(path.read_text(encoding="utf-8"))))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
            print(f"report.py: cannot read {path}: {exc}", file=sys.stderr)
            return 2
    report = render(merge(documents), load_evidence())
    if regenerating:
        try:
            analysis = ANALYSIS.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError) as exc:
            print(f"report.py: cannot read {ANALYSIS}: {exc}", file=sys.stderr)
            return 2
        report = f"{report.rstrip()}\n\n{analysis.rstrip()}"
    print(report)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
