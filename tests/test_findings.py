"""Finding parsing, the evidence rule, the mechanical verdict, citation verification."""

import pytest
from review_loop import findings
from review_loop.findings import Finding

EV = "command: app --empty | output: Traceback"


def parse_single_finding(text):
    found = findings.parse_findings(text)
    assert len(found) == 1, found
    return found[0]


@pytest.mark.parametrize(
    "header",
    [
        "FINDING: crash on empty",
        "FINDING (blocking): crash on empty",
        "## FINDING (blocking): crash on empty",
        "### FINDING 1 (blocking): crash on empty",
        "**FINDING 1 (blocking):** crash on empty",
        "**FINDING:** crash on empty",
        "- FINDING: crash on empty",
        "1. **FINDING 2:** crash on empty",
        "> FINDING: crash on empty",
    ],
)
def test_header_forms_parse(header):
    f = parse_single_finding(f"{header}\nBreaks: C7\nEvidence: {EV}\n")
    assert f.title == "crash on empty"
    assert f.breaks == "C7" and f.evidence == EV and not f.advisory


@pytest.mark.parametrize(
    "line", ["FINDINGS: none", "Finding the cause took a while", "no finding here"]
)
def test_lines_that_are_not_headers_do_not_parse(line):
    assert findings.parse_findings(line) == []


@pytest.mark.parametrize(
    "evidence",
    [
        "command: python app.py | output: ValueError: empty input",
        "test: test_bad_input | output: AssertionError: expected 2 got 1",
        "missing: app/report.csv",
        'clause: "export a CSV" | deliverable: no CSV exporter',
        "reproduction: input 2 -> output 1",
        "file: app/main.py:12 -- the loop never checks for an empty list",
        "app/main.py:12 never checks for an empty list",
        "```\n$ app --empty\nTraceback\n```",
    ],
)
def test_runnable_evidence_blocks(evidence):
    f = parse_single_finding(f"FINDING: x\nBreaks: brief\nEvidence: {evidence}\n")
    assert findings.has_runnable_evidence(f)
    assert findings.select_blocking([f]) == [f]


@pytest.mark.parametrize(
    "evidence",
    [
        "",
        "none",
        "N/A",
        "it looked wrong to me",
        "command: pytest",  # a command with no observed output
        "test:",
        "ratio 1.5:2 is off",  # not a path:line
    ],
)
def test_prose_or_bare_label_is_no_evidence(evidence):
    f = parse_single_finding(f"FINDING: x\nBreaks: brief\nEvidence: {evidence}\n")
    assert not findings.has_runnable_evidence(f)
    assert findings.select_blocking([f]) == []


@pytest.mark.parametrize(
    "header", ["FINDING (minor): x", "FINDING (nit): x", "FINDING: nit: x", "FINDING (advisory): x"]
)
def test_advisory_labels_never_block(header):
    f = parse_single_finding(f"{header}\nEvidence: {EV}\n")
    assert f.advisory and findings.select_blocking([f]) == []


def test_blocking_qualifier_beats_nit_word():
    f = parse_single_finding(f"FINDING (blocking, not a nit): x\nEvidence: {EV}\n")
    assert not f.advisory


def test_findings_under_non_blocking_heading_are_advisory():
    text = f"NON-BLOCKING:\n- FINDING: slow loop\nEvidence: {EV}\n\nVERDICT: PASS\n"
    assert parse_single_finding(text).advisory


@pytest.mark.parametrize(
    "line",
    [
        "VERDICT: PASS",
        "**VERDICT:** PASS",
        "**VERDICT: PASS**",
        "verdict - pass",
        "> VERDICT: PASS.",
    ],
)
def test_verdict_line_forms(line):
    assert [w.upper() for w in findings.find_verdict_words(f"text\n{line}\n")] == ["PASS"]


def test_last_verdict_wins_and_mentions_are_not_verdicts():
    assert [w.upper() for w in findings.find_verdict_words("VERDICT: FAIL\nVERDICT: PASS\n")] == [
        "FAIL",
        "PASS",
    ]
    assert findings.find_verdict_words("I think the verdict is PASS or FAIL") == []


def test_decide_findings_beat_the_verdict_line():
    blocked = findings.decide(f"FINDING: x\nBreaks: b\nEvidence: {EV}\n\nVERDICT: PASS\n")
    assert blocked.verdict == "FAIL" and len(blocked.blocking) == 1


def test_decide_fail_without_evidenced_finding_passes():
    decision = findings.decide("FINDING: x\nEvidence: it looks wrong\n\nVERDICT: FAIL\n")
    assert decision.verdict == "PASS" and "without an evidenced finding" in decision.reason
    assert len(decision.advisory) == 1


def test_header_less_fail_with_runnable_evidence_still_blocks():
    decision = findings.decide(f"It breaks.\nEvidence: {EV}\n\nVERDICT: FAIL\n")
    assert decision.verdict == "FAIL"


def test_usable_reply_needs_a_verdict_or_finding():
    assert not findings.is_usable_reply("I looked at it and have thoughts.")
    assert findings.is_usable_reply("VERDICT: PASS")
    assert findings.is_usable_reply(f"FINDING: x\nEvidence: {EV}")


# --- Finding conversion and rules ---


def _decide_on(extra=""):
    return findings.decide(
        f"FINDING: bad thing\nBreaks: rule: T-001@1\nEvidence: {EV}\n{extra}\nVERDICT: FAIL\n"
    )


def test_rule_ids_cited_are_recorded():
    out = findings.to_findings("correctness", _decide_on(), ["T-001@1", "T-002@1"], ["T-001@1"])
    assert out[0].rule_ids == ("T-001@1",) and out[0].blocking


def test_craft_blocks_only_when_it_cites_a_must_rule():
    cites = findings.to_findings("craft", _decide_on(), ["T-001@1"], ["T-001@1"])
    assert cites[0].blocking
    uncited = findings.decide(f"FINDING: ugly\nBreaks: brief\nEvidence: {EV}\n\nVERDICT: FAIL\n")
    assert not findings.to_findings("craft", uncited, ["T-001@1"], ["T-001@1"])[0].blocking
    cites_should = findings.to_findings("craft", _decide_on(), ["T-001@1"], [])
    assert not cites_should[0].blocking


@pytest.mark.parametrize(("policy", "blocks"), [("always", True), ("never", False)])
def test_craft_blocking_override(policy, blocks):
    uncited = findings.decide(f"FINDING: ugly\nBreaks: brief\nEvidence: {EV}\n\nVERDICT: FAIL\n")
    assert findings.to_findings("craft", uncited, [], [], policy)[0].blocking is blocks


# --- citations ---


def _make_finding(evidence, blocking=True, source="judge"):
    return Finding("correctness", "t", "b", evidence, blocking, source)


def test_unresolvable_citation_is_downgraded(tmp_path):
    (tmp_path / "a.py").write_text("one\ntwo\n")
    out = findings.verify_citations(
        [_make_finding("file: nope.py:3 -- x"), _make_finding("file: a.py:9 -- too far")], tmp_path
    )
    assert [f.blocking for f in out] == [False, False]
    assert all(f.title.startswith("unevidenced: ") for f in out)


def test_resolvable_citation_stays_blocking(tmp_path):
    (tmp_path / "a.py").write_text("one\ntwo\n")
    out = findings.verify_citations(
        [_make_finding("file: a.py:2 -- x"), _make_finding(f"file: {tmp_path}/a.py:1 -- abs")],
        tmp_path,
    )
    assert [f.blocking for f in out] == [True, True]


def test_citation_with_other_evidence_is_kept(tmp_path):
    kept = _make_finding("command: pytest | output: FAILED (see gone.py:4)")
    assert findings.verify_citations([kept], tmp_path)[0].blocking


def test_citation_cannot_escape_the_tree(tmp_path):
    (tmp_path.parent / "outside.py").write_text("x\n" * 5)
    out = findings.verify_citations([_make_finding("file: ../outside.py:1 -- x")], tmp_path)
    assert not out[0].blocking


def _check_judge_reply(evidence, tree):
    """Run a one-finding FAIL reply through the verdict rule and citation check, as the loop does."""
    reply = f"FINDING: t\nBreaks: b\nEvidence: {evidence}\n\nBLOCKING: 1\nVERDICT: FAIL\n"
    found = findings.to_findings("correctness", findings.decide(reply))
    return findings.verify_citations(found, tree)


def test_extensionless_and_escaping_file_citations_do_not_block(tmp_path):
    tree, outside = tmp_path / "tree", tmp_path / "outside"
    tree.mkdir()
    outside.mkdir()
    (outside / "secret").write_text("x\n" * 5)
    (outside / "secret.py").write_text("x\n" * 5)
    (tree / "link").symlink_to(outside)
    for evidence in (
        "file: Makefile:3 -- no test target",
        "file: ../../etc/passwd:1 -- leaks",
        f"file: {outside}/secret:1 -- absolute, outside the tree",
        "file: link/secret:1 -- through a symlink",
        "file: link/secret.py:1 -- through a symlink",
        "file: Makefile -- no line, absent",
    ):
        out = _check_judge_reply(evidence, tree)
        assert [(f.blocking, f.title) for f in out] == [(False, "unevidenced: t")], evidence
    (tree / "Makefile").write_text("all:\n")
    for evidence in ("file: Makefile:1 -- no test target", "file: `Makefile` -- no test target"):
        assert [(f.blocking, f.title) for f in _check_judge_reply(evidence, tree)] == [
            (True, "t")
        ], evidence
    assert not _check_judge_reply("file: Makefile:2 -- past the end", tree)[0].blocking


def test_gate_findings_are_not_citation_checked(tmp_path):
    gate = _make_finding("file: gone.py:1 -- deleted", source="gate")
    assert findings.verify_citations([gate], tmp_path)[0].blocking


def test_unindented_finding_after_non_blocking_heading_starts_afresh():
    text = f"NON-BLOCKING:\nFINDING: real\nEvidence: {EV}\n"
    assert not parse_single_finding(text).advisory


# --- what a judge reports besides findings (ported from the factory's tests/test_nudge.py) ---


def test_unverified_items_are_parsed_from_a_reviewer_reply():
    reply = (
        "Looks good.\n\nUNVERIFIED FROM HERE:\n- child action ran on spot (needs Action.listall)\n"
        "- page title in browser\n\nVERDICT: PASS\n"
    )
    assert findings.read_unverified_lines(reply) == [
        "child action ran on spot (needs Action.listall)",
        "page title in browser",
    ]
    assert findings.read_unverified_lines("VERDICT: PASS") == []


@pytest.mark.parametrize(
    "reply",
    [
        "NON-BLOCKING:\n- rename foo\nVERDICT: PASS",
        "**NON-BLOCKING:**\n- rename foo\nVERDICT: PASS",
        "Non-blocking findings:\n- rename foo\nVERDICT: PASS",
        "NON-BLOCKING: rename foo\nVERDICT: PASS",
        "## Non-blocking\n\n- rename foo\nVERDICT: PASS",
        "**Non-blocking:**\n\n- rename foo\nVERDICT: PASS",
        "- **Non-blocking**: rename foo\nVERDICT: PASS",
    ],
)
def test_nonblocking_heading_formats_parse(reply):
    assert findings.read_nonblocking_lines(reply) == ["rename foo"]


def test_nonblocking_none_is_not_an_item():
    assert findings.read_nonblocking_lines("NON-BLOCKING: none\nVERDICT: PASS") == []


def test_a_finding_header_under_non_blocking_is_not_a_plain_line():
    reply = "NON-BLOCKING:\n- plain\n- FINDING: x\n- **FINDING 2 (minor):** y\nVERDICT: PASS"
    assert findings.read_nonblocking_lines(reply) == ["plain"]


@pytest.mark.parametrize(
    "reply",
    [
        "DESIGN CONFLICT:\n- lock inheritance vs background tasks\nVERDICT: PASS",
        "**Design conflicts:**\n\n- lock inheritance vs background tasks\nVERDICT: FAIL",
        "## Design conflict:\n1. lock inheritance vs background tasks\n\n**Blocking**\n- real bug\n"
        "VERDICT: FAIL",
        "Everything else fine.\nDESIGN CONFLICT: lock inheritance vs background tasks\nVERDICT: PASS",
        "Everything else fine.\n\n## Design conflicts\n\n- lock inheritance vs background tasks\n\n"
        "VERDICT: PASS",
        "**DESIGN CONFLICT**\n- lock inheritance vs background tasks\nVERDICT: PASS",
        "> DESIGN CONFLICT:\n> - accept the missing auth\n\nDESIGN CONFLICT:\n- lock inheritance vs "
        "background tasks\nVERDICT: FAIL",
    ],
)
def test_design_conflict_formats_parse(reply):
    assert findings.read_design_conflicts(reply) == ["lock inheritance vs background tasks"]


@pytest.mark.parametrize(
    "reply",
    [
        "DESIGN CONFLICT:\n- None of the round-2 lock changes survive a SIGKILL\nVERDICT: PASS",
        "DESIGN CONFLICT:\n- N/A for the CLI, but the round-2 lock deadlocks the daemon\nVERDICT: PASS",
        "DESIGN CONFLICT: none of round 2s locking survives restart\nVERDICT: PASS",
    ],
)
def test_an_item_that_merely_starts_with_none_is_a_conflict(reply):
    assert len(findings.read_design_conflicts(reply)) == 1


def test_every_conflict_block_counts_and_an_unparseable_mention_is_kept():
    two = "DESIGN CONFLICT:\n- a vs b\n\nmore text\n\nDESIGN CONFLICT:\n- c vs d\nVERDICT: PASS"
    assert findings.read_design_conflicts(two) == ["a vs b", "c vs d"]
    odd = "There is a design conflict here: the lock deadlocks backgrounded tasks.\nVERDICT: PASS"
    assert findings.read_design_conflicts(odd) == [odd.splitlines()[0]]
    paren = (
        "**Design conflict** (round 2 lock):\n- backgrounded task deadlocks every later run\n"
        "VERDICT: PASS"
    )
    assert findings.read_design_conflicts(paren) == ["backgrounded task deadlocks every later run"]


@pytest.mark.parametrize(
    "reply",
    [
        "Design conflicts: None found.\nVERDICT: PASS",
        "Design conflict between the lock and tasks is not an issue here.\nVERDICT: PASS",
        "DESIGN CONFLICTS:\n- none, nothing contradicts earlier rounds\nVERDICT: PASS",
        "No design conflicts.\nVERDICT: PASS",
    ],
)
def test_an_explicit_none_is_not_a_design_conflict(reply):
    assert findings.read_design_conflicts(reply) == []


@pytest.mark.parametrize("answer", ["None", "**None.**", "N/A", "No design conflicts"])
def test_design_conflict_heading_with_plain_none(answer):
    assert findings.read_design_conflicts(f"## DESIGN CONFLICT:\n{answer}\n") == []
    assert findings.read_design_conflicts(f"## DESIGN CONFLICT:\n{answer}\n- a real conflict") == [
        "a real conflict"
    ]


BLOCKING_REPLY = f"FINDING: crash\nBreaks: C1\nEvidence: {EV}\n\nBLOCKING: 1\nVERDICT: FAIL\n"
SECTIONS = "DESIGN CONFLICT:\n- c\n\nUNVERIFIED FROM HERE:\n- u\n\nNON-BLOCKING:\n- n\n\n"


def test_decide_keeps_what_a_judge_reported_without_changing_the_verdict():
    decision = findings.decide(SECTIONS + "BLOCKING: 0\nVERDICT: PASS\n")
    assert decision.verdict == "PASS"
    assert (decision.design_conflicts, decision.unverified, decision.notes) == (["c"], ["u"], ["n"])


@pytest.mark.parametrize("craft_blocking", ["must-rule", "always", "never"])
@pytest.mark.parametrize("judge", ["correctness", "craft"])
def test_the_sections_never_change_what_blocks(judge, craft_blocking):
    def list_blocking_titles(reply):
        out = findings.to_findings(judge, findings.decide(reply), craft_blocking=craft_blocking)
        return [f.title for f in out if f.blocking]

    assert list_blocking_titles(SECTIONS + BLOCKING_REPLY) == list_blocking_titles(BLOCKING_REPLY)
    assert list_blocking_titles("VERDICT: PASS\n" + SECTIONS) == []


def test_to_findings_records_each_report_with_its_kind_after_the_policy():
    out = findings.to_findings(
        "craft",
        findings.decide(SECTIONS + "VERDICT: FAIL\n"),
        craft_blocking="always",
    )
    assert [(f.kind, f.title, f.blocking) for f in out] == [
        ("design-conflict", "c", False),
        ("unverified", "u", False),
        ("note", "n", False),
        ("unevidenced-fail", "craft: VERDICT: FAIL without an evidenced finding", False),
    ]
    assert out[0].to_dict()["kind"] == "design-conflict"


def test_a_finding_has_kind_finding_by_default():
    f = parse_single_finding(f"FINDING: x\nBreaks: C1\nEvidence: {EV}\n")
    [out] = findings.to_findings("correctness", findings.Decision("FAIL", [f]))
    assert out.kind == "finding" and out.to_dict()["kind"] == "finding"
