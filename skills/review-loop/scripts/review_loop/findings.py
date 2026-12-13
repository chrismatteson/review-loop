"""Reading a reviewer's findings, and the one mechanical rule that turns them into a verdict.

Ported from flyte-agent-factory `_findings.py` (Apache-2.0, unionai-oss/flyte-agent-factory); the
finding-check stage and the prompt texts were left out (the texts live in references/judges/).

Pure: standard library only. The findings decide the verdict, not the reply's `VERDICT:` line: a finding
blocks when it is not advisory and its evidence is in a form someone else can re-run and has content: a
`command:` or `test:` with its `| output:`, an `Output:` line or a fenced block, a `missing:`, `clause:`,
`reproduction:` or `file:` with text after the label (a label may sit behind list or emphasis markup,
`- **test:**`), a fenced block, or a `path:line` whose path has a letter in it; a bare label or prose is
"no evidence". The parser is tolerant about the markup around a finding and strict about that substance.

Added for review-loop: `Finding` (what the rest of the package passes around, from a judge or the gate) and
`verify_citations`, which downgrades a finding whose only evidence is citations (`file:` targets and
`path:line`) that do not exist in the reviewed tree.

Also ported, from flyte-agent-factory `_review.py`: the readers for what a judge reports besides findings
(`read_design_conflicts`, `read_unverified_lines`, `read_nonblocking_lines`). They never change the
verdict; `to_findings` records what they read as advisory `Finding`s with a `kind`, so nothing a judge
reports is dropped.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass, field, replace
from pathlib import Path

# One verdict per line, last line wins. Tolerates the markdown a model wraps around the line
# (`**VERDICT:** PASS`, `**VERDICT: PASS**`, backticks, a quote or heading prefix), a `-` or dash for the
# colon, trailing punctuation and one short parenthetical. A line that merely mentions both words is not
# a verdict: the word must follow the separator directly, and nothing else may trail it.
# This is also what ends a finding (`_is_section`): keep it exactly this narrow, or a per-finding
# `Verdict: FAIL - reproduced` line would cut a finding off from its evidence.
VERDICT = re.compile(
    r"^[ \t>#*_`]*VERDICT[*_`]*[ \t]*[:\-–—][*_`]*[ \t]*[*_`]*(PASS|FAIL)[*_`]*[ \t]*[.!]?"
    r"[ \t]*(?:\([^()\n]{0,80}\))?[ \t]*[.!]?[*_`]*[ \t\r]*$",
    re.MULTILINE | re.IGNORECASE,
)
# The extra forms a judge writes for the same line: `Final verdict: PASS`, `Overall verdict = FAIL`, `=` as
# the separator. No free-text reason tail: a reason can hedge ("PASS - but it fails on X"), and a reply
# left with no verdict is asked again (`loop._ask_judge`). Read through `find_verdict_words`, never for a
# section boundary.
VERDICT_VARIANT = re.compile(
    r"^[ \t>#*_`]*(?:(?:FINAL|OVERALL)[ \t*_`]+)?VERDICT[*_`]*[ \t]*[:=\-–—][*_`]*[ \t]*[*_`]*(PASS|FAIL)"
    r"[*_`]*[ \t]*[.!]?[ \t]*(?:\([^()\n]{0,80}\))?[ \t]*[.!]?[*_`]*[ \t\r]*$",
    re.MULTILINE | re.IGNORECASE,
)


def find_verdict_words(text: str) -> list[str]:
    """Return the verdict words in `text`, in order: the strict lines if there are any, else a variant.

    A variant never overrides a strict line, so a reply with a strict `VERDICT:` line reads exactly as it
    did before the variants existed. A variant counts only as the reply's last non-blank line, outside a
    code fence and not `>`-quoted: the judge's own closing line, never one it quoted from the author.
    """
    strict = VERDICT.findall(text or "")
    if strict:
        return strict
    lines = [line for line in (text or "").splitlines() if line.strip()]
    if not lines or lines[-1].lstrip().startswith(">"):
        return []
    if sum(1 for line in lines if _FENCE.match(line)) % 2:
        return []
    return VERDICT_VARIANT.findall(lines[-1])


# Anything a model puts before a keyword: indentation, quote, heading, emphasis, list bullet or number.
_LEAD = r"(?:[ \t>#*_`-]|\d+[.)][ \t]*)*"
# The qualifier is only a number, a parenthetical and markup (`FINDING 2 (blocking):**`), so prose that
# starts with the word ("Finding the cause was hard: ...") is not a header.
_HEADER = re.compile(
    rf"^{_LEAD}FINDING(?![A-Za-z0-9])"
    r"(?P<qualifier>[ \t*_`#]*(?:\d+)?[ \t*_`]*(?:\([^()\n]{0,50}\))?[ \t*_`]*):(?P<title>.*)$",
    re.IGNORECASE,
)
# A header written as a list item (`- FINDING: x`) belongs to the section it sits in; one at the start of
# a line starts afresh, so an earlier NON-BLOCKING section cannot demote it.
_LIST_ITEM = re.compile(r"^(?:[ \t]+|[ \t>]*(?:[-*+]|\d+[.)])[ \t])")
_EVIDENCE = re.compile(
    rf"^{_LEAD}Evidence(?:[ \t]*\([^()\n]{{0,60}}\))?[*_`]*[ \t]*:[*_`]*[ \t]*(?P<rest>.*)$",
    re.IGNORECASE,
)
_BREAKS = re.compile(rf"^{_LEAD}Breaks[*_`]*[ \t]*:[*_`]*[ \t]*(?P<rest>.*)$", re.IGNORECASE)
_FENCE = re.compile(r"^[ \t]*(?:```|~~~)")
# A section line is a header, not a sentence that starts with the word: the keyword, at most a short
# label (NON-BLOCKING only: findings/issues/notes/items) or a
# parenthetical, then a colon or nothing but markup to the end of the line. `BLOCKING: <n>` and `CRITERIA:`
# count only when nothing but markup follows. "Non-blocking in isolation but they break C3", "Criteria: C3
# says Z.", "BLOCKING: 1 of these two paths crash." and "- non-blocking aside: slow" stay inside the finding.
_PAREN = r"(?:[ \t]*\([^()\n]{0,80}\))?"
_TAIL = r"[*_`]*[ \t\r]*$"
_NONBLOCKING_SECTION = re.compile(
    rf"^[ \t>#*_`]*NON-?BLOCKING(?![A-Za-z])(?:[ \t]+(?:findings|issues|notes|items))?{_PAREN}"
    rf"[*_`]*[ \t]*(?::.*|{_TAIL})$",
    re.IGNORECASE,
)
# The other lines that end a finding, or end a NON-BLOCKING section.
_SECTION = re.compile(
    rf"^{_LEAD}(?:"
    rf"(?:UNVERIFIED FROM HERE|DESIGN CONFLICTS?|NEW REQUIREMENTS?)(?![A-Za-z]){_PAREN}[*_`]*[ \t]*"
    rf"(?::.*|{_TAIL})"
    rf"|CRITERIA(?![A-Za-z]){_PAREN}(?:[*_`]*[ \t]*:)?{_TAIL}"
    rf"|BLOCKING[*_`]*[ \t]*:[*_`]*[ \t]*`?\d+`?{_TAIL}"
    r")$",
    re.IGNORECASE,
)
_ADVISORY_LABEL = re.compile(
    r"(?<!not )(?<!non-)\b(?:minor|nit|advisory|non-?blocking)\b", re.IGNORECASE
)
# A qualifier that also says the finding blocks (`blocking, not a nit`) is never advisory.
_BLOCKING_QUALIFIER = re.compile(r"(?<!non-)(?<!non )\bblocking\b", re.IGNORECASE)
# Evidence that says there is none is not evidence.
_NO_EVIDENCE = re.compile(r"^[\s*_`]*(?:none|n/?a|nothing|-+|—)[\s.*_`]*$", re.IGNORECASE)
# Evidence in a form someone else can re-run, as the judge prompt asks. A label alone is not evidence: it
# needs content after it, and `command:`/`test:` need the observed output (`| output: <text>` or an
# `Output:` line) or a fence.
# The `path:line` form needs a letter in the path so a ratio like `1.5:2` is not taken for one.
# A label may sit behind list or emphasis markup (`- **test:** ...`), as judges write it.
_MARKUP = r"[ \t>*_`+-]*"
_CONTENT_LABEL = re.compile(
    rf"^{_MARKUP}(?:missing|clause|reproduction)[*_`]*\s*:[ \t*_`]*[^\s*_`]",
    re.IGNORECASE | re.MULTILINE,
)
# A `file:` label is a citation, not evidence on its own: it counts here so the finding reaches
# `verify_citations`, which keeps it blocking only if its target resolves inside the reviewed tree. The
# target is the first word after the label, with or without an extension or a `:line`, because a
# judge can cite `Makefile:3` or `../../etc/passwd:1` and both must be checked, not trusted.
_FILE_LABEL = re.compile(
    rf"^{_MARKUP}file[*_`]*\s*:[ \t*`]*(?P<target>[^\s*`]\S*)", re.IGNORECASE | re.MULTILINE
)
_OUTPUT = re.compile(
    rf"(?:\||^{_MARKUP})\s*output[*_`]*\s*:[ \t*_`]*[^\s*_`]", re.IGNORECASE | re.MULTILINE
)
_PATH_LINE = re.compile(r"(?<![\w.])[\w./-]*[A-Za-z][\w./-]*\.[A-Za-z]\w*:\d+")
# A finding the reviewer itself labelled minor stays advisory however good its evidence is.
_ADVISORY_TITLE = re.compile(r"(?:minor|nit|advisory|non-?blocking):", re.IGNORECASE)


def _is_advisory_qualifier(qualifier: str) -> bool:
    """Return whether a `FINDING (...)` qualifier marks it advisory without also calling it blocking."""
    return bool(_ADVISORY_LABEL.search(qualifier)) and not _BLOCKING_QUALIFIER.search(qualifier)


@dataclass(frozen=True)
class ParsedFinding:
    """One `FINDING` block of a reviewer's reply, as parsed."""

    title: str
    body: str  # everything after the header line, up to the end of the block
    breaks: str  # the `Breaks:` line's text, or ""
    evidence: str  # what follows `Evidence:`, which may run over several lines, or ""
    advisory: bool


def _is_section(line: str) -> bool:
    return bool(_SECTION.match(line) or _NONBLOCKING_SECTION.match(line) or VERDICT.match(line))


def _read_keyword_content(lines: list[str]) -> tuple[str, str]:
    """Return (the `Breaks:` line's text, the text of every `Evidence:` entry) from one block's lines."""
    breaks = ""
    entries: list[list[str]] = []
    current: list[str] | None = None
    fenced = False
    for line in lines:
        if not fenced and (m := _EVIDENCE.match(line)):
            current = [m.group("rest")]
            entries.append(current)
        elif not fenced and (m := _BREAKS.match(line)):
            breaks = breaks or m.group("rest").strip()
            current = None
        elif current is not None:
            current.append(line)
        if _FENCE.match(line):
            fenced = not fenced
    texts = ["\n".join(entry).strip() for entry in entries]
    # A bare fence or bullet is not evidence: something has to be written.
    return breaks, "\n".join(t for t in texts if re.search(r"\w", t) and not _NO_EVIDENCE.match(t))


def parse_findings(text: str) -> list[ParsedFinding]:
    """Return every `FINDING` block in a reviewer's reply, in order."""
    found: list[ParsedFinding] = []
    header: re.Match[str] | None = None
    lines: list[str] = []
    advisory_section = False
    fenced = False

    def close_block() -> None:
        if header is None:
            return
        breaks, evidence = _read_keyword_content(lines)
        title = header.group("title").strip(" \t*_`")
        advisory = (
            advisory_section
            or _is_advisory_qualifier(header.group("qualifier"))
            or bool(_ADVISORY_TITLE.match(title))
        )
        found.append(ParsedFinding(title, "\n".join(lines).strip(), breaks, evidence, advisory))

    for line in (text or "").splitlines():
        if not fenced:
            if m := _HEADER.match(line):
                close_block()
                header, lines = m, []
                advisory_section = advisory_section and bool(_LIST_ITEM.match(line))
                continue
            if _is_section(line):
                close_block()
                header, lines = None, []
                # A NON-BLOCKING heading opens a section that lasts until another one begins.
                advisory_section = bool(_NONBLOCKING_SECTION.match(line))
                continue
        if _FENCE.match(line):
            fenced = not fenced
        if header is not None:
            lines.append(line)
    close_block()
    return found or _synthesize_header_less_finding(text)


def _synthesize_header_less_finding(text: str) -> list[ParsedFinding]:
    """Return the one finding a reply that fails without any `FINDING` header stands for, or none.

    The whole reply stands as the finding, so a FAIL whose evidence is runnable but whose header is missing
    still blocks. Prose alone has no evidence to run.
    """
    if not _is_last_verdict_fail(text):
        return []
    lines = (text or "").splitlines()
    for i, line in enumerate(lines):
        if not _EVIDENCE.match(line):
            continue
        breaks, evidence = _read_keyword_content(lines[i:])
        if not has_runnable_evidence(ParsedFinding("", "", breaks, evidence, False)):
            continue
        title = next((t.strip(" \t*_`#") for t in reversed(lines[:i]) if t.strip(" \t*_`#")), "")
        return [ParsedFinding(title, (text or "").strip(), breaks, evidence, False)]
    return []


def _has_fence(text: str) -> bool:
    return any(_FENCE.match(line) for line in text.splitlines())


def has_runnable_evidence(finding: ParsedFinding) -> bool:
    """Return whether the finding's evidence is in a form someone else can re-run, as the prompt requires."""
    text = finding.evidence
    if not text:
        return False
    if _has_fence(text) or _PATH_LINE.search(text):
        return True
    # `command: pytest` alone is a label with a command and no observed failure; the output is what a
    # checker compares against.
    return bool(_FILE_LABEL.search(text) or _CONTENT_LABEL.search(text) or _OUTPUT.search(text))


def select_blocking(findings: list[ParsedFinding]) -> list[ParsedFinding]:
    """Return the findings that block: not advisory, and with evidence someone else can re-run.

    A missing `Breaks:` line does not make a finding non-blocking: a reviewer who forgets the line has not
    made the defect any less real, and demoting it would weaken the review. Prose evidence ("it looked
    wrong") is "no evidence", exactly as a missing `Evidence:` line is.
    """
    return [f for f in findings if has_runnable_evidence(f) and not f.advisory]


def _is_last_verdict_fail(text: str) -> bool:
    verdicts = find_verdict_words(text)
    return bool(verdicts) and verdicts[-1].upper() == "FAIL"


def is_usable_reply(text: str) -> bool:
    """Return whether a judge's reply carries a verdict or a finding at all (else the round is undecided)."""
    return bool(find_verdict_words(text)) or bool(parse_findings(text))


# --- what a judge reports besides findings ---
# Ported from flyte-agent-factory `_review.py` (`_design_conflicts`, `_unverified_lines`, `_NONBLOCKING`,
# `_heading_lines`), Apache-2.0. The factory hands conflicts to an arbiter; here they go to the human.

_CONFLICT_WORDS = re.compile(r"design[ \t]+conflicts?", re.IGNORECASE)
# A label line: optional markdown, the words, optional bold/parenthetical, optional colon, rest.
_CONFLICT_LABEL = re.compile(
    r"^[ \t#*_\-]*(?:\d+[.)][ \t]*)?[*_]*design[ \t]+conflicts?[*_]*[ \t]*(\([^)]*\))?[*_]*[ \t]*(:)?[*_]*"
    r"[ \t]*(.*)$",
    re.IGNORECASE,
)
_BULLET = re.compile(r"^[ \t]*(?:[-*]|\d+[.)])[ \t]+(.+)$")
# A whole "none" answer, optionally explained -- not an item that merely starts "None of ...".
_NONE_ITEM = re.compile(
    r"^[*_ \t]*(none|n/?a|no (?:design )?conflicts?)[*_ \t]*(?:[.,;:!]|--|—|–|$)", re.IGNORECASE
)
_NONE_PROSE = re.compile(
    r"design[ \t]+conflicts?[*_ \t]*:?[*_ \t]*(none|n/?a)[*_ \t]*(?:[.,;:!]|--|—|–|$)"
    r"|no[ \t]+design[ \t]+conflicts?"
    r"|design[ \t]+conflicts?[^.\n]*\b(not an issue|none found|nothing contradicts)",
    re.IGNORECASE,
)
_UNVERIFIED = re.compile(r"UNVERIFIED FROM HERE:?\s*\n((?:[ \t]*[-*\d].*\n?)+)", re.IGNORECASE)
# Tolerates `**NON-BLOCKING:**`, `Non-blocking findings:` and an item on the heading line.
_NONBLOCKING = re.compile(
    r"^[ \t#*_-]*NON-BLOCKING(?: findings)?[*_]*:?[*_]*[ \t]*(.*)\n?(?:[ \t]*\n)*((?:[ \t]*[-*\d].*\n?)*)",
    re.IGNORECASE | re.MULTILINE,
)


def read_design_conflicts(text: str) -> list[str]:
    """Return every design conflict a judge reported, failing closed.

    A judge told "do not fail on it, report it" may have passed work because of it, so a conflict the
    parser misses ships unseen. Every `DESIGN CONFLICT` block counts (heading with or without a colon,
    bold, `##`, inline), each bullet under it is an item, and a mention that parses to nothing is kept as
    its own line rather than vanishing. Only an explicit "none" is dropped, and a `>`-quoted line (the
    author's text, quoted) is skipped.
    """
    items: list[str] = []
    lines = (text or "").splitlines()
    i = 0
    while i < len(lines):
        line = lines[i]
        i += 1
        if line.lstrip().startswith(">") or not _CONFLICT_WORDS.search(line):
            continue
        if _NONE_PROSE.search(line):
            continue
        label = _CONFLICT_LABEL.match(line)
        found: list[str] = []
        said_none = False
        if label:
            rest = label.group(3).strip().strip("*_ ")
            if rest and not _NONE_ITEM.match(rest):
                found.append(f"{label.group(1) or ''} {rest}".strip())
            while i < len(lines):
                following = lines[i]
                if not following.strip():
                    if found:
                        break
                    i += 1
                    continue
                bullet = _BULLET.match(following)
                if not bullet:
                    if _NONE_ITEM.match(following):
                        said_none = True
                        i += 1
                        continue
                    break
                i += 1
                if _NONE_ITEM.match(bullet.group(1)):
                    said_none = True
                else:
                    found.append(bullet.group(1).strip())
        if not found and not said_none:
            # Mentioned but unparseable: the human reads the line itself.
            found.append(line.strip())
        items += found
    return items


def read_unverified_lines(text: str) -> list[str]:
    """Return the `UNVERIFIED FROM HERE` items a reviewer reported, if any."""
    out: list[str] = []
    for block in _UNVERIFIED.findall(text or ""):
        out += [line.strip(" -*\t") for line in block.splitlines() if line.strip()]
    return out


def read_nonblocking_lines(text: str) -> list[str]:
    """Return the plain lines under a reviewer's `NON-BLOCKING:` heading.

    A `FINDING:` header written as a bullet there is a finding, already kept by `parse_findings`, so it
    is not listed a second time.
    """
    out: list[str] = []
    for match in _NONBLOCKING.finditer(text or ""):
        for block in (g for g in match.groups() if g):
            for raw in block.splitlines():
                item = raw.strip(" -*\t")
                if item and item.lower().rstrip(".") not in ("none", "n/a", "nothing"):
                    if not _HEADER.match(raw) and not _HEADER.match(item):
                        out.append(item)
    return out


# --- the verdict ---


@dataclass
class Decision:
    """The verdict on one reply, with the findings that make it."""

    verdict: str  # "PASS" | "FAIL"
    blocking: list[ParsedFinding] = field(default_factory=list)
    advisory: list[ParsedFinding] = field(default_factory=list)
    # Not findings, so they never change the verdict: what the judge reported under its other headings.
    design_conflicts: list[str] = field(default_factory=list)
    unverified: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    # Set when the reply says `VERDICT: FAIL` without an evidenced finding: the round passes, and
    # `to_findings` records this as a note naming the judge.
    reason: str = ""


def decide(text: str) -> Decision:
    """Return the verdict for a reply: the single mechanical rule.

    Findings decide, not the `VERDICT:` line: a blocking, evidenced finding under `VERDICT: PASS` is a FAIL
    (the prompt tells the judge FINDING blocks are only for blocking findings), and a FAIL with no
    evidenced finding is a PASS (nothing anyone can re-run).
    """
    parsed = parse_findings(text)
    blocking = select_blocking(parsed)
    advisory = [f for f in parsed if f not in blocking]
    conflicts = read_design_conflicts(text)
    unverified = read_unverified_lines(text)
    notes = read_nonblocking_lines(text)
    if blocking:
        return Decision("FAIL", blocking, advisory, conflicts, unverified, notes)
    reason = "VERDICT: FAIL without an evidenced finding" if _is_last_verdict_fail(text) else ""
    return Decision("PASS", [], advisory, conflicts, unverified, notes, reason)


# --- the findings the rest of the package passes around ---


# What a `Finding` is. Only "finding" can block; the rest are what a judge reported besides findings.
KIND_FINDING = "finding"
KIND_NOTE = "note"  # a plain `NON-BLOCKING:` line
KIND_DESIGN_CONFLICT = (
    "design-conflict"  # for the human: the judge objects to what an earlier round required
)
KIND_UNVERIFIED = "unverified"  # a claim the judge could not check from the review copy
KIND_UNEVIDENCED_FAIL = "unevidenced-fail"  # `VERDICT: FAIL` with no evidenced finding


@dataclass(frozen=True)
class Finding:
    """One finding from a judge or from the mechanical gate, as recorded in the ledger and reports."""

    judge: str  # completeness | correctness | craft | gate
    title: str
    breaks: str
    evidence: str
    blocking: bool
    source: str  # "judge" | "gate"
    rule_ids: tuple[str, ...] = ()
    kind: str = KIND_FINDING

    def to_dict(self) -> dict[str, object]:
        """Return the finding as JSON-ready data."""
        return {
            "judge": self.judge,
            "title": self.title,
            "breaks": self.breaks,
            "evidence": self.evidence,
            "blocking": self.blocking,
            "source": self.source,
            "rule_ids": list(self.rule_ids),
            "kind": self.kind,
        }


def find_cited_rule_ids(finding: ParsedFinding, rule_ids: Iterable[str]) -> tuple[str, ...]:
    """Return which of `rule_ids` (`ENG-004@1` or `ENG-004`) the finding's text cites, in rule order."""
    text = f"{finding.title}\n{finding.breaks}\n{finding.body}"
    cited = []
    for rule_id in rule_ids:
        bare = rule_id.split("@")[0]
        if re.search(rf"(?<![\w.-]){re.escape(bare)}(?:@\d+)?(?![\w.-])", text):
            cited.append(rule_id)
    return tuple(cited)


def to_findings(
    judge: str,
    decision: Decision,
    rule_ids: Iterable[str] = (),
    must_ids: Iterable[str] = (),
    craft_blocking: str = "must-rule",
) -> list[Finding]:
    """Return the decision's findings as `Finding`s, applying the craft blocking policy.

    `craft_blocking`: "must-rule" (a craft finding blocks only when it cites an active MUST rule),
    "always" (evidence is enough) or "never". The other judges' evidenced findings always block.
    The decision's conflicts, unverified claims, notes and unevidenced FAIL follow as non-blocking
    findings of their own `kind`, after the policy, so no policy can make them block.
    """
    rule_ids, must = list(rule_ids), set(must_ids)
    out: list[Finding] = []
    for parsed, is_blocking in [(f, True) for f in decision.blocking] + [
        (f, False) for f in decision.advisory
    ]:
        cited = find_cited_rule_ids(parsed, rule_ids)
        blocking = is_blocking
        if blocking and judge == "craft":
            blocking = craft_blocking == "always" or (
                craft_blocking == "must-rule" and bool(must & set(cited))
            )
        out.append(
            Finding(judge, parsed.title, parsed.breaks, parsed.evidence, blocking, "judge", cited)
        )
    reported = (
        (KIND_DESIGN_CONFLICT, decision.design_conflicts),
        (KIND_UNVERIFIED, decision.unverified),
        (KIND_NOTE, decision.notes),
        (KIND_UNEVIDENCED_FAIL, [f"{judge}: {decision.reason}"] if decision.reason else []),
    )
    for kind, lines in reported:
        out += [Finding(judge, line, "", "", False, "judge", kind=kind) for line in lines]
    return out


# `path`, `path:12`, and the range and column forms `path:12-15`, `path:12:3`, whose first number counts.
_CITATION_SPLIT = re.compile(r"^(?P<path>.+?)(?::(?P<line>\d+)(?:[-–:]\d+)?)?$")


def _find_citations(evidence: str) -> list[tuple[str, int | None]]:
    """Return every (path, line or None) the evidence cites: `file:` targets and bare `path.ext:line`."""
    found = [m.group("target").rstrip("`*,;:.)") for m in _FILE_LABEL.finditer(evidence)]
    found += _PATH_LINE.findall(evidence)
    out = []
    for citation in found:
        match = _CITATION_SPLIT.match(citation)
        if match:
            line = match.group("line")
            out.append((match.group("path"), int(line) if line else None))
    return out


def _resolves_citation(path: str, line: int | None, tree_root: Path) -> bool:
    # A judge in the snapshot may cite the absolute path it saw.
    if path.startswith(str(tree_root) + "/"):
        path = path[len(str(tree_root)) + 1 :]
    # The single resolver: `resolve()` follows `..` and symlinks, so any escape lands outside the root.
    target = (tree_root / path).resolve()
    if not target.is_relative_to(tree_root.resolve()) or not target.is_file():
        return False
    if line is None:
        return True
    try:
        with target.open("rb") as handle:
            lines = sum(1 for _ in handle)
    except OSError:
        return False
    return lines >= line


def _has_only_citation_evidence(evidence: str) -> bool:
    """Return whether nothing but citations makes this evidence runnable."""
    return not (_has_fence(evidence) or _OUTPUT.search(evidence) or _CONTENT_LABEL.search(evidence))


def verify_citations(findings: list[Finding], tree_root: Path) -> list[Finding]:
    """Return `findings` with unresolvable-citation-only blocking findings downgraded to advisory.

    A citation (a `file:` target, or a `path:line`) resolves when it names an existing file inside the
    reviewed snapshot with at least that many lines. A blocking finding whose only evidence is citations,
    none of which resolve, becomes advisory with the title prefix `unevidenced:`. Gate findings are not
    judged here.
    """
    out = []
    for finding in findings:
        citations = _find_citations(finding.evidence)
        if (
            finding.source == "judge"
            and finding.blocking
            and citations
            and _has_only_citation_evidence(finding.evidence)
            and not any(_resolves_citation(path, line, tree_root) for path, line in citations)
        ):
            finding = replace(finding, blocking=False, title=f"unevidenced: {finding.title}")
        out.append(finding)
    return out
