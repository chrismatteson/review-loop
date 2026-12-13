"""The review loop: rounds, convergence, escalation, caching by fingerprint; deadline, signals, lock."""

import json
import os
import re
import signal
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

import pytest
from conftest import FAKES, load_existing_task
from review_loop import loop, procs, report, state
from test_engines import assert_all_dead, is_alive, read_spawned_pids


def block_reply(*titles, cite="python src/app.py ''"):
    blocks = "".join(
        f'FINDING: {t}\nBreaks: acceptance: "handles empty input"\n'
        f"Evidence: command: {cite} | output: Traceback {t}\n\n"
        for t in titles
    )
    return f"{blocks}BLOCKING: {len(titles)}\nVERDICT: FAIL\n"


def read_judge_calls(h, judge):
    return [c for c in h.read_calls() if c["judge"] == judge]


# --- pass, block, caching ---


def test_pass_runs_three_judges_and_records_the_round(h):
    h.pin()
    outcome = h.review()
    assert (outcome.kind, outcome.round) == (loop.PASS, 1)
    assert sorted(c["judge"] for c in h.read_calls()) == ["completeness", "correctness", "craft"]
    task = load_existing_task(h.root)
    assert (task["status"], task["round"], task["scores"]) == ("passed", 1, [0])
    assert (state.locate_state_dir(h.root) / "reports" / "round-1.md").is_file()


def test_a_passing_round_report_lists_the_notes_and_asks_for_no_fix(h):
    h.pin()
    h.reply(
        "craft",
        "NON-BLOCKING:\nFINDING: the loop could be a comprehension\nBreaks: rule: style\n"
        "Evidence: file: src/app.py:1\n\nBLOCKING: 0\nVERDICT: PASS\n",
    )
    outcome = h.review()
    assert outcome.kind == loop.PASS
    text = Path(outcome.report_path).read_text()
    assert text.startswith("review-loop review passed in round 1.")
    assert "- [craft] the loop could be a comprehension" in text
    assert "Fix these" not in text and "blocking finding(s)" not in text


def test_judges_run_in_the_snapshot_with_uncommitted_work(h):
    h.pin()
    h.write("src/new.py", "x = 1\n")
    h.review()
    files = h.read_calls()[0]["files"]
    assert "src/new.py" in files and h.read_calls()[0]["cwd"] != str(h.root)


def test_untracked_nested_repo_is_reviewed(h):
    from review_loop import gitwork

    h.pin()
    h.write("vendor/lib/lib.py", "x = 1\n")
    h.run_git("-C", "vendor/lib", "init", "-q")
    # git lists the nested repo as one directory entry, not as its files.
    assert "vendor/lib/" in h.run_git("ls-files", "--others", "--exclude-standard").splitlines()
    before = gitwork.fingerprint_changes(h.root, load_existing_task(h.root)["base"])
    assert h.review().kind == loop.PASS
    assert "vendor/lib/lib.py" in h.read_calls()[0]["files"]
    h.write("vendor/lib/lib.py", "x = 2\n")
    assert gitwork.fingerprint_changes(h.root, load_existing_task(h.root)["base"]) != before


def test_block_returns_findings_and_counts_a_round(h):
    h.pin()
    h.reply("correctness", block_reply("crash on empty input"))
    outcome = h.review()
    assert (outcome.kind, outcome.round, outcome.max_rounds) == (loop.BLOCK, 1, 8)
    assert [f.title for f in outcome.findings if f.blocking] == ["crash on empty input"]
    assert "round 1 of 8" in outcome.reason and "Traceback crash on empty input" in outcome.reason
    assert load_existing_task(h.root)["scores"] == [1]


def test_unchanged_fingerprint_after_pass_skips_the_engine(h):
    h.pin()
    assert h.review().kind == loop.PASS
    first = len(h.read_calls())
    again = h.review()
    assert again.kind == loop.PASS and "unchanged" in again.reason
    assert len(h.read_calls()) == first


def test_change_after_pass_starts_a_new_review(h):
    h.pin()
    h.review()
    h.write("src/app.py", "def run(x):\n    return x or 0\n")
    h.reply("correctness", block_reply("regression"))
    outcome = h.review()
    assert outcome.kind == loop.BLOCK and outcome.round == 2
    assert len(h.read_calls()) == 6


def test_next_round_prompts_carry_prior_findings_and_other_judges(h):
    h.pin()
    h.reply("correctness", block_reply("crash on empty input"))
    h.review()
    h.reply("correctness", "VERDICT: PASS\n")
    h.review()
    last = {c["judge"]: c["prompt"] for c in h.read_calls()[-3:]}
    assert "round 2 of at most 8" in last["correctness"]
    assert "Your findings from round 1" in last["correctness"]
    assert "crash on empty input" in last["correctness"]
    # other judges see it as an earlier requirement, not as their own finding
    assert "What earlier reviewers required" in last["craft"]
    assert "Your findings from round 1" not in last["craft"]


def test_unresolvable_citation_is_advisory_not_blocking(h):
    h.pin()
    h.reply(
        "correctness",
        "FINDING: ghost\nBreaks: brief\nEvidence: file: nowhere.py:40 -- bad\n\nVERDICT: FAIL\n",
    )
    outcome = h.review()
    assert outcome.kind == loop.PASS
    assert [f.title for f in outcome.findings] == ["unevidenced: ghost"]


def test_craft_finding_without_a_must_rule_is_advisory(h):
    h.pin()
    h.reply("craft", block_reply("naming"))
    outcome = h.review()
    assert outcome.kind == loop.PASS and not outcome.findings[0].blocking


def test_craft_finding_citing_a_must_rule_blocks(h):
    pack = h.write("rules.toml", '[[rule]]\nid = "R-1"\nlevel = "MUST"\ntext = "Be tidy."\n')
    h.write_config(f'[standards]\nextend = false\npacks = ["{pack}"]\n')
    h.pin()
    h.reply("craft", block_reply("naming rule: R-1@1"))
    outcome = h.review()
    assert outcome.kind == loop.BLOCK and outcome.findings[0].rule_ids == ("R-1@1",)


# --- undecided ---


@pytest.mark.parametrize("mode", ["crash", "garbage"])
def test_undecided_round_does_not_count_and_retries_once(h, monkeypatch, mode):
    h.pin()
    monkeypatch.setenv("FAKE_MODE_CORRECTNESS", mode)
    outcome = h.review()
    assert outcome.kind == loop.BLOCK and outcome.undecided
    assert outcome.reason.startswith("review could not run:")
    task = load_existing_task(h.root)
    assert (task["round"], task["scores"], task["undecided_streak"]) == (0, [], 1)
    assert len(read_judge_calls(h, "correctness")) == 2  # first try plus one retry
    assert len(read_judge_calls(h, "craft")) == 1


def test_timeout_is_undecided(h, monkeypatch):
    h.write_config("[reviewer]\ntimeout = 1\n")
    h.pin()
    monkeypatch.setenv("FAKE_MODE", "hang")
    outcome = h.review()
    assert outcome.undecided and "timed out after 1s" in outcome.reason
    assert load_existing_task(h.root)["round"] == 0


def test_three_undecided_rounds_escalate(h, monkeypatch):
    h.pin()
    monkeypatch.setenv("FAKE_MODE", "crash")
    assert [h.review().kind for _ in range(3)] == [loop.BLOCK, loop.BLOCK, loop.ESCALATE]


def test_decided_round_resets_the_undecided_streak(h, monkeypatch):
    h.pin()
    monkeypatch.setenv("FAKE_MODE", "crash")
    h.review()
    monkeypatch.delenv("FAKE_MODE")
    h.reply("correctness", block_reply("x"))
    h.review()
    assert load_existing_task(h.root)["undecided_streak"] == 0


def test_a_failed_judge_does_not_hide_another_judges_blocking_finding(h, monkeypatch):
    h.pin()
    monkeypatch.setenv("FAKE_MODE_CRAFT", "crash")
    h.reply("correctness", block_reply("real bug"))
    outcome = h.review()
    assert outcome.kind == loop.BLOCK and not outcome.undecided and outcome.round == 1
    assert "Not every judge could run" in outcome.reason


def test_no_engine_is_undecided(h, monkeypatch):
    h.pin()
    monkeypatch.setenv("PATH", "/usr/bin:/bin")
    outcome = h.review()
    assert outcome.undecided and "no reviewer engine available" in outcome.reason


# --- convergence ---


def test_stalled_scores_escalate_at_round_three(h):
    h.pin()
    kinds = []
    for titles in [("a1", "a2"), ("b1",), ("c1", "c2", "c3")]:
        h.reply("correctness", block_reply(*titles))
        kinds.append(h.review().kind)
    # scores 2, 1, 3: the last is not below the one two rounds back
    assert kinds == [loop.BLOCK, loop.BLOCK, loop.ESCALATE]
    assert load_existing_task(h.root)["status"] == "escalated"
    assert (state.locate_state_dir(h.root) / "ESCALATION.md").is_file()


def test_steady_progress_is_not_a_stall(h):
    h.pin()
    kinds = []
    for titles in [("a1", "a2", "a3"), ("b1", "b2"), ("c1",)]:
        h.reply("correctness", block_reply(*titles))
        kinds.append(h.review().kind)
    assert kinds == [loop.BLOCK] * 3


def test_same_finding_three_rounds_running_is_a_stall(h):
    h.pin()
    h.reply("correctness", block_reply("Same Thing", "d1", "d2"))
    h.review()
    h.reply("correctness", block_reply("same thing!", "e1"))
    h.review()
    h.reply("correctness", block_reply("SAME THING"))
    outcome = h.review()
    assert outcome.kind == loop.ESCALATE
    assert (
        "Decide the conflict" in outcome.reason
        and "came back three rounds running" in outcome.reason
    )


def test_max_rounds_grants_up_to_two_extra_when_not_stalled(h):
    h.write_config("[review]\nmax_rounds = 2\n")
    h.pin()
    results = []
    for titles in [("a1", "a2", "a3", "a4"), ("b1", "b2", "b3"), ("c1", "c2"), ("d1",)]:
        h.reply("correctness", block_reply(*titles))
        outcome = h.review()
        results.append((outcome.kind, outcome.max_rounds))
    assert results == [(loop.BLOCK, 2), (loop.BLOCK, 3), (loop.BLOCK, 4), (loop.ESCALATE, 4)]
    task = load_existing_task(h.root)
    assert task["grants"] == 2 and task["status"] == "escalated"


@pytest.mark.parametrize(
    ("scores", "expected"),
    [
        ((1, 1), [(loop.BLOCK, 2), (loop.ESCALATE, 2)]),  # flat at the cap: no grant
        ((1, 2), [(loop.BLOCK, 2), (loop.ESCALATE, 2)]),  # rising at the cap: no grant
        ((2, 1), [(loop.BLOCK, 2), (loop.BLOCK, 3)]),  # falling at the cap: one grant
    ],
)
def test_extra_round_at_the_cap_only_while_findings_fall(h, scores, expected):
    h.write_config("[review]\nmax_rounds = 2\n")
    h.pin()
    results = []
    for n, score in enumerate(scores):
        h.reply("correctness", block_reply(*[f"r{n}x{i}" for i in range(score)]))
        outcome = h.review()
        results.append((outcome.kind, outcome.max_rounds))
    assert results == expected
    if expected[-1][0] == loop.ESCALATE:
        last = state.read_rounds(h.root)[-1]
        assert (last["kind"], last["why"], last["round"]) == ("escalation", "max_rounds", 2)


def test_a_single_round_at_the_cap_is_not_a_trend_and_escalates(h):
    h.write_config("[review]\nmax_rounds = 1\n")
    h.pin()
    h.reply("correctness", block_reply("a1", "a2"))
    outcome = h.review()
    assert (outcome.kind, outcome.max_rounds) == (loop.ESCALATE, 1)
    assert state.read_rounds(h.root)[-1]["why"] == "max_rounds"


def test_escalated_task_allows_stops_until_the_human_resumes(h):
    h.write_config("[review]\nmax_rounds = 1\n")
    h.pin()
    h.reply("correctness", block_reply("r0x0", "r0x1"))  # one round at the cap: no trend, no grant
    last = h.review()
    assert last.kind == loop.ESCALATE
    calls = len(h.read_calls())
    stop = h.review()
    assert stop.kind == loop.UNREVIEWED and len(h.read_calls()) == calls
    assert state.read_rounds(h.root)[-1]["kind"] == "escalated"
    loop.resume_task(h.root)
    h.reply_all("VERDICT: PASS\n")
    assert h.review(manual=True).kind == loop.PASS


# --- no task / not enabled ---


def test_not_enabled_without_review_loop_dir(h):
    import shutil

    shutil.rmtree(h.root / ".review-loop")
    h.write("src/app.py", "changed\n")
    assert h.review().kind == loop.NOT_APPLICABLE and h.read_calls() == []


def test_enforce_always_enables_without_review_loop_dir(h, monkeypatch, tmp_path):
    import shutil

    shutil.rmtree(h.root / ".review-loop")
    cfg = tmp_path / "home" / "config" / "review-loop"
    cfg.mkdir(parents=True)
    (cfg / "config.toml").write_text('[gate]\nenforce = "always"\n')
    h.write("src/app.py", "changed\n")
    assert h.review(session_id="s1").kind == loop.BLOCK


def test_no_task_and_clean_tree_is_allowed(h):
    assert h.review().kind == loop.NOT_APPLICABLE


def test_no_task_with_changes_blocks_once_per_session(h):
    h.write("src/app.py", "def run(x):\n    return 2\n")
    first = h.review(session_id="s1")
    assert first.kind == loop.BLOCK and "review-loop pin" in first.reason
    assert h.review(session_id="s1").kind == loop.UNREVIEWED
    assert h.review(session_id="s2").kind == loop.BLOCK


def test_no_task_continuation_stop_is_allowed(h):
    h.write("src/app.py", "def run(x):\n    return 2\n")
    assert h.review(session_id="s1", stop_hook_active=True).kind == loop.UNREVIEWED


def test_pin_requires_criteria_and_records_base(h):
    (h.root / ".review-loop/CRITERIA.md").write_text("  \n")
    with pytest.raises(loop.TaskError, match="missing or empty"):
        h.pin()
    h.write(".review-loop/CRITERIA.md", "- ok\n")
    task = h.pin()
    assert task["base"] == h.run_git("rev-parse", "HEAD").strip() and task["round"] == 0


def test_repin_starts_a_fresh_ledger(h):
    h.pin()
    h.reply_all("VERDICT: PASS\n")
    assert h.review().kind == loop.PASS
    h.pin()
    assert state.read_task_rounds(h.root) == [] and load_existing_task(h.root)["round"] == 0
    # The earlier task's rounds stay on record: pin appends a marker instead of wiping the ledger.
    assert [r["kind"] for r in state.read_rounds(h.root)] == ["pin", "round", "pin"]


# --- escalation is resumed only by the human ---


def escalate(h):
    h.write_config("[review]\nmax_rounds = 1\n")
    h.pin()
    h.reply("correctness", block_reply("r0x0", "r0x1"))  # one round at the cap: no trend, no grant
    last = h.review()
    assert last.kind == loop.ESCALATE


def make_active(h):
    h.pin()
    h.reply("correctness", block_reply("x"))
    assert h.review().kind == loop.BLOCK


@pytest.mark.parametrize(("setup", "hint"), [(make_active, "--amend"), (escalate, "resume")])
def test_plain_pin_on_active_or_escalated_task_is_refused(h, setup, hint):
    # Re-pinning would move the base past the unreviewed work and drop an escalation.
    setup(h)
    h.write(".review-loop/CRITERIA.md", "# Done\n\n- nothing\n")
    h.write("src/app.py", "def run(x):\n    return None\n")
    h.commit("new base")
    task, ledger = load_existing_task(h.root), state.read_rounds(h.root)
    with pytest.raises(loop.TaskError, match=hint):
        h.pin()
    assert load_existing_task(h.root) == task and state.read_rounds(h.root) == ledger
    assert (state.locate_state_dir(h.root) / "criteria.pinned.md").read_text() == (
        "# Done\n\n- handles empty input\n"
    )


def test_pin_after_pass_with_new_work_is_refused(h):
    h.pin()
    h.reply_all("VERDICT: PASS\n")
    assert h.review().kind == loop.PASS
    h.write("src/app.py", "def run(x):\n    return None\n")
    h.commit("unreviewed work")
    task = load_existing_task(h.root)
    with pytest.raises(loop.TaskError, match="changed since"):
        h.pin()
    assert load_existing_task(h.root) == task
    # Once that work has been reviewed and passed, a new task may start from it.
    assert h.review().kind == loop.PASS
    assert h.pin()["base"] == h.run_git("rev-parse", "HEAD").strip()


def test_manual_review_of_an_escalated_task_reports_and_does_not_resume(h):
    escalate(h)
    calls = len(h.read_calls())
    again = h.review(manual=True)
    assert again.kind == loop.ESCALATE and "review-loop resume" in again.reason
    assert "# review-loop escalation" in again.reason and again.report_path.endswith(
        "ESCALATION.md"
    )
    assert len(h.read_calls()) == calls and load_existing_task(h.root)["status"] == "escalated"


def test_resume_restarts_the_window(h):
    escalate(h)
    before = load_existing_task(h.root)["round"]
    task = loop.resume_task(h.root)
    assert (task["status"], task["round_base"], task["grants"], task["scores"]) == (
        "active",
        before,
        0,
        [],
    )
    h.reply_all("VERDICT: PASS\n")
    assert h.review(manual=True).kind == loop.PASS


def test_resume_needs_an_escalated_task(h):
    with pytest.raises(loop.TaskError, match="no pinned task"):
        loop.resume_task(h.root)
    h.pin()
    with pytest.raises(loop.TaskError, match="not escalated"):
        loop.resume_task(h.root)


def test_amend_does_not_resume_an_escalated_task(h):
    escalate(h)
    h.write(".review-loop/CRITERIA.md", "# Done\n\n- less\n")
    loop.amend_task(h.root, "narrower")
    assert load_existing_task(h.root)["status"] == "escalated"


def assert_scores_match_the_window(h):
    task = load_existing_task(h.root)
    window = state.select_window_rounds(state.read_task_rounds(h.root), task)
    assert task["scores"] == [r["score"] for r in window]


def stall_on(h, title, start=0):
    """Review three changed trees that all block on `title`; return the outcome kinds."""
    h.reply("correctness", block_reply(title))
    kinds = []
    for i in range(start, start + 3):
        h.write("src/app.py", f"v{i}\n")
        kinds.append(h.review().kind)
        assert_scores_match_the_window(h)
    return kinds


def test_the_first_round_after_resume_is_judged_in_a_fresh_window(h):
    h.pin()
    assert stall_on(h, "same bug")[-1] == loop.ESCALATE
    loop.resume_task(h.root)
    h.write("src/app.py", "after resume\n")
    assert h.review().kind == loop.BLOCK
    assert_scores_match_the_window(h)


def test_the_first_round_after_amending_an_active_task_is_judged_in_a_fresh_window(h):
    h.pin()
    h.reply("correctness", block_reply("same bug"))
    for i in range(2):
        h.write("src/app.py", f"v{i}\n")
        assert h.review().kind == loop.BLOCK
    h.write(".review-loop/CRITERIA.md", "# Done\n\n- handles empty input\n- and more\n")
    loop.amend_task(h.root, "wider")
    h.write("src/app.py", "after amend\n")
    out = h.review()
    assert (out.kind, load_existing_task(h.root)["scores"]) == (loop.BLOCK, [1])
    assert_scores_match_the_window(h)


def test_a_finding_recurring_inside_the_new_window_still_escalates(h):
    h.pin()
    stall_on(h, "same bug")
    loop.resume_task(h.root)
    out_kinds = stall_on(h, "same bug", start=10)
    assert out_kinds == [loop.BLOCK, loop.BLOCK, loop.ESCALATE]
    escalation = (state.locate_state_dir(h.root) / "ESCALATION.md").read_text()
    assert 'Decide the conflict: "same bug" came back three rounds running' in escalation


def test_a_single_round_escalation_after_resume_does_not_claim_a_recurrence(h):
    escalate(h)  # max_rounds = 1, blocking on r0x0 and r0x1
    loop.resume_task(h.root)
    h.write("src/app.py", "after resume\n")
    out = h.review()
    assert out.kind == loop.ESCALATE
    assert "three rounds running" not in out.recommendation
    assert "rounds 2 onwards" in Path(out.report_path).read_text()


def test_new_work_after_a_pass_keeps_scores_and_window_in_step(h):
    h.pin()
    assert h.review().kind == loop.PASS
    assert_scores_match_the_window(h)
    h.reply("correctness", block_reply("new bug"))
    h.write("src/app.py", "more work\n")
    assert h.review().kind == loop.BLOCK
    assert_scores_match_the_window(h)
    assert load_existing_task(h.root)["scores"] == [1]


@pytest.mark.parametrize("why", ["max_rounds", "stalled", "undecided", "bounces"])
def test_every_escalation_report_says_how_to_continue(h, why):
    h.pin()
    text = report.render_escalation_report(why, load_existing_task(h.root), [], [])
    assert "review-loop resume" in text


@pytest.mark.parametrize(
    ("why", "scores", "rounds", "expected"),
    [
        ("undecided", [], [], "engine CLI runs"),
        ("bounces", [], [], "gate or its config keeps failing"),
        ("stalled", [3, 2, 2], [], "Review the remaining blocking findings by hand"),
        ("stalled", [1, 3], [], "Split the task"),
        ("stalled", [3, 1], [], "Accept with caveats"),
        (
            "stalled",
            [2, 2, 2],
            [{"kind": "round", "findings": [{"title": "Same", "blocking": True}]}] * 3,
            "came back three rounds running",
        ),
    ],
)
def test_recommendation_texts(why, scores, rounds, expected):
    text = report.recommend(why, scores, rounds)
    assert expected in text
    if why in ("undecided", "bounces") or "three rounds" in expected:
        assert "review-loop resume" in text
    assert "`review-loop review`" not in text


def test_judges_see_the_original_criteria_labelled_as_such_after_an_amend(h):
    h.write(".review-loop/CRITERIA.md", "- ORIGCRIT app prints 2\n- keep\n")
    h.pin()
    h.write(".review-loop/CRITERIA.md", "- keep\n")
    loop.amend_task(h.root, "narrow")
    assert load_existing_task(h.root)["original_criteria"] == "- ORIGCRIT app prints 2\n- keep\n"
    h.review()
    prompt = h.read_calls()[0]["prompt"]
    original = prompt.index("Original criteria, as pinned")
    assert original < prompt.index("- ORIGCRIT app prints 2") < prompt.index("Amendment 1: narrow")
    assert "--- .review-loop/CRITERIA.md (pinned)" in prompt and "-- ORIGCRIT" in prompt
    assert "Judge against the original" in prompt


def test_original_criteria_survive_two_amends(h):
    h.pin()
    for text in ("- first edit\n", "- second edit\n"):
        h.write(".review-loop/CRITERIA.md", text)
        loop.amend_task(h.root, "edit")
    assert load_existing_task(h.root)["original_criteria"] == "# Done\n\n- handles empty input\n"


@pytest.mark.parametrize(
    ("text", "problem"),
    [
        ("{}", "`base` is missing"),
        ("[]", "not a JSON object"),
        ('{"status": "nope"}', "is missing"),
        ("[" * 100000 + "]" * 100000, "RecursionError"),
    ],
)
def test_a_task_file_of_the_wrong_shape_is_a_state_error(h, text, problem):
    h.pin()
    (state.locate_state_dir(h.root) / "task.json").write_text(text)
    with pytest.raises(state.StateError, match=re.escape(problem)):
        state.load_task(h.root)


@pytest.mark.parametrize(
    ("change", "problem"),
    [
        (lambda t: t.update(status="nope"), "unknown status 'nope'"),
        (lambda t: t.update(round="1"), "`round` is missing or not of type int"),
        (lambda t: t["pinned"].pop(".review-loop/config.toml"), "`pinned` lacks"),
        (lambda t: t.update(scores=["x"]), "`scores`"),
        (lambda t: t.update(amendments=[{}]), "every amendment"),
    ],
)
def test_every_field_of_a_loaded_task_is_checked(h, change, problem):
    task = h.pin()
    change(task)
    state.save_task(h.root, task)
    with pytest.raises(state.StateError, match=re.escape(problem)):
        state.load_task(h.root)


def test_a_task_pinned_before_the_original_was_recorded_still_loads_until_amended(h):
    task = h.pin()
    del task["original_criteria"]
    state.save_task(h.root, task)
    assert load_existing_task(h.root)["original_criteria"] == task["pinned"][task["criteria_path"]]
    task["amendments"] = [{"reason": "r", "changed": [], "diff": ""}]
    state.save_task(h.root, task)
    with pytest.raises(state.StateError, match="`original_criteria` is missing"):
        state.load_task(h.root)


def test_two_amendments_are_both_shown_to_judges_and_the_human(h):
    h.pin()
    h.write(".review-loop/CRITERIA.md", "# Done\n\n- first edit\n")
    loop.amend_task(h.root, "reason one")
    h.write(".review-loop/CRITERIA.md", "# Done\n\n- second edit\n")
    loop.amend_task(h.root, "reason two")
    h.review()
    prompt = h.read_calls()[0]["prompt"]
    for needle in (
        "Amendment 1: reason one",
        "Amendment 2: reason two",
        "+- first edit",
        "+- second edit",
    ):
        assert needle in prompt
    from review_loop import report

    text = report.render_escalation_report("stalled", load_existing_task(h.root), [], [])
    for needle in ("reason one", "reason two", "+- first edit", "+- second edit"):
        assert needle in text


def test_deleting_review_loop_dir_after_pin_does_not_disable_the_gate(h):
    import shutil

    h.pin()
    shutil.rmtree(h.root / ".review-loop")
    h.write("src/app.py", "changed\n")
    outcome = h.review()
    assert outcome.kind == loop.BLOCK
    assert h.read_calls() == []  # the gate (criteria file missing) blocks before any judge runs


# --- deadline, signals, snapshot isolation, lock, ledger ---

LAUNCHER = Path(__file__).parents[1] / "skills/review-loop/scripts/review-loop.py"
WORK = "def run(x):\n    return x or 0\n"


def wait_until(condition, seconds=30):
    give_up = time.monotonic() + seconds
    while not condition():
        assert time.monotonic() < give_up, "timed out waiting"
        time.sleep(0.05)


def list_reapers(under):
    """Return the pids of the reapers whose record is under `under`; other reviews' reapers do not count."""
    pattern = f"reap_when_closed.* {re.escape(str(under))}/"
    return subprocess.run(["pgrep", "-f", pattern], capture_output=True, text=True).stdout.split()


@pytest.fixture
def hanging(h, tmp_path, monkeypatch):
    """A pinned task with new work, and reviewers that start a grandchild and hang; the pid file."""
    pids = tmp_path / "pids"
    h.pin()
    h.write("src/app.py", WORK)
    monkeypatch.setenv("FAKE_MODE", "spawn")
    monkeypatch.setenv("FAKE_PIDS", str(pids))
    return pids


def are_all_hanging(pids):
    return pids.is_file() and len(pids.read_text().splitlines()) == 3


def start(argv, stdin=""):
    """Start the real CLI in the background with `stdin` as its whole input."""
    # A file, not a pipe: communicate() later must not find a stdin it already closed.
    with tempfile.TemporaryFile("w+") as given:
        given.write(stdin)
        given.seek(0)
        return subprocess.Popen(
            [sys.executable, str(LAUNCHER), *argv],
            stdin=given,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )


def start_hook(h, hanging):
    """Run the real hook in a subprocess and return it once all three reviewers are hanging."""
    hook = start(["hook", "--host", "claude"], json.dumps({"session_id": "s1", "cwd": str(h.root)}))
    wait_until(lambda: are_all_hanging(hanging))
    return hook


def list_leftover_snapshots(h):
    snapshots = state.locate_snapshots_dir(h.root)
    return sorted(p.name for p in snapshots.iterdir()) if snapshots.is_dir() else []


@pytest.mark.parametrize("signum", [signal.SIGTERM, signal.SIGINT, signal.SIGHUP])
def test_sigterm_and_sigint_kill_reviewers_and_clean_up(h, hanging, signum):
    hook = start_hook(h, hanging)
    hook.send_signal(signum)
    out, err = hook.communicate(timeout=30)
    assert hook.returncode == 0 and "Traceback" not in err
    message = json.loads(out)["systemMessage"]
    assert "without a passing review (interrupted)" in message
    assert signal.Signals(signum).name in message
    assert_all_dead(read_spawned_pids(hanging))
    assert list_leftover_snapshots(h) == []
    last = state.read_rounds(h.root)[-1]
    assert (last["kind"], last["why"]) == ("unreviewed", "interrupted")
    assert load_existing_task(h.root)["status"] == "active"


def test_sigkill_then_next_review_sweeps_and_records_no_pass(h, hanging, monkeypatch):
    hook = start_hook(h, hanging)
    # The backstop is for a review whose reaper is gone too; without this the reaper kills them at once.
    subprocess.run(["pkill", "-KILL", "-P", str(hook.pid), "-f", "reap_when_closed"], check=True)
    hook.kill()
    hook.communicate(timeout=30)
    # SIGKILL runs no cleanup: the reviewers live on in their own sessions, the scratch dir stays.
    assert len(list_leftover_snapshots(h)) == 1 and all(
        is_alive(p) for p in read_spawned_pids(hanging)
    )
    assert [e["kind"] for e in state.read_rounds(h.root)] == ["pin"]
    monkeypatch.delenv("FAKE_MODE")
    outcome = h.review()
    assert_all_dead(read_spawned_pids(hanging))
    assert list_leftover_snapshots(h) == []
    assert outcome.kind == loop.PASS
    assert [e["kind"] for e in state.read_rounds(h.root)] == ["pin", "round"]


@pytest.fixture
def reaped(h):
    """Kill whatever a test's review left behind, from its record, even when the test failed."""
    yield
    for record in state.locate_snapshots_dir(h.root).glob("*/processes"):
        procs.kill_recorded(record)


def is_group_gone(pgid):
    try:
        os.killpg(pgid, 0)
    except ProcessLookupError:
        return True
    return False


def test_sigkill_of_the_review_makes_its_reaper_kill_the_judges(h, hanging, reaped):
    hook = start_hook(h, hanging)
    # Each judge leads its own group, so its pid is the pgid the reaper has recorded.
    pgids = [int(line.split()[0]) for line in hanging.read_text().splitlines()]
    assert len(pgids) == 3 and not any(is_group_gone(p) for p in pgids)
    assert len(list_reapers(state.locate_snapshots_dir(h.root))) == 1
    hook.kill()
    hook.communicate(timeout=30)
    wait_until(lambda: all(is_group_gone(p) for p in pgids))
    # The record stays for the backstop; the reaper has nothing left to do.
    assert len(list_leftover_snapshots(h)) == 1


ODD_NOTE = "tab\t newline\n josé 日本 trailing "


@pytest.fixture
def odd_argv_judge(h, tmp_path, monkeypatch):
    """One judge whose argv `ps` cannot show as recorded; reviewers run under LC_ALL=C."""
    monkeypatch.setenv("LC_ALL", "C")
    command = json.dumps([str(FAKES / "engine.py"), "--note", ODD_NOTE])  # JSON strings are TOML's
    h.write_config(
        f'[reviewer]\nengine = "custom"\ncommand = {command}\n[review]\njudges = ["correctness"]\n'
    )
    pids = tmp_path / "pids"
    h.pin()
    h.write("src/app.py", WORK)
    monkeypatch.setenv("FAKE_MODE", "spawn")
    monkeypatch.setenv("FAKE_PIDS", str(pids))
    return pids


def are_all_hanging_one(pids):
    return pids.is_file() and len(pids.read_text().splitlines()) == 1


def test_sigkill_reaper_kills_a_judge_whose_argv_ps_cannot_show(h, odd_argv_judge, reaped):
    hook = start(["hook", "--host", "claude"], json.dumps({"session_id": "s1", "cwd": str(h.root)}))
    wait_until(lambda: are_all_hanging_one(odd_argv_judge))
    pgid = int(odd_argv_judge.read_text().split()[0])
    assert not is_group_gone(pgid)
    hook.kill()
    hook.communicate(timeout=30)
    wait_until(lambda: is_group_gone(pgid))


def test_sigkill_then_next_review_sweeps_a_judge_whose_argv_ps_cannot_show(
    h, odd_argv_judge, monkeypatch
):
    hook = start(["hook", "--host", "claude"], json.dumps({"session_id": "s1", "cwd": str(h.root)}))
    wait_until(lambda: are_all_hanging_one(odd_argv_judge))
    subprocess.run(["pkill", "-KILL", "-P", str(hook.pid), "-f", "reap_when_closed"], check=True)
    hook.kill()
    hook.communicate(timeout=30)
    assert all(is_alive(p) for p in read_spawned_pids(odd_argv_judge))
    monkeypatch.delenv("FAKE_MODE")
    h.review()
    assert_all_dead(read_spawned_pids(odd_argv_judge))


@pytest.fixture(params=[0, 3], ids=["member-at-once", "member-after-3s"])
def leaderless_judge(request, h, tmp_path, monkeypatch):
    """One judge whose leader exits after it starts a background member; the pid file and the member kill.

    The pid file gets `<leader pid> <member pid>` once the member runs. The member is killed at teardown
    whatever the test did, so a failing test leaves no `sleep` behind.
    """
    pids = tmp_path / "pids"
    # A file named `fail` beside the pid file turns it into a reviewer that fails at once (the sweep test's
    # second review), which the pinned config cannot be edited to do.
    script = (
        f"cat >/dev/null; [ -e {tmp_path}/fail ] && exit 1;"
        f" sleep {request.param}; sleep 600 & echo $$ $! >> {pids}"
    )
    command = json.dumps(["sh", "-c", script])
    h.write_config(
        f'[reviewer]\nengine = "custom"\ncommand = {command}\n[review]\njudges = ["correctness"]\n'
    )
    h.pin()
    h.write("src/app.py", WORK)
    yield pids
    if pids.is_file():
        for pid in read_spawned_pids(pids):
            try:
                os.kill(pid, signal.SIGKILL)
            except ProcessLookupError:
                pass


def start_leaderless_hook(h, pids):
    """Run the real hook until its judge's leader has exited with the member still running."""
    hook = start(["hook", "--host", "claude"], json.dumps({"session_id": "s1", "cwd": str(h.root)}))
    wait_until(lambda: pids.is_file() and len(pids.read_text().split()) == 2)
    leader, member = read_spawned_pids(pids)
    wait_until(lambda: not is_alive(leader))
    assert is_alive(member)
    return hook, member


def test_sigkill_reaper_kills_a_group_whose_leader_has_exited(h, leaderless_judge, reaped):
    hook, member = start_leaderless_hook(h, leaderless_judge)
    try:
        hook.kill()
        hook.communicate(timeout=30)
        wait_until(lambda: not is_alive(member))
    finally:
        hook.kill()


def test_sigkill_then_next_review_sweeps_a_group_whose_leader_has_exited(
    h, leaderless_judge, reaped, tmp_path
):
    hook, member = start_leaderless_hook(h, leaderless_judge)
    try:
        # The sweep is for a review whose reaper is gone too. It only has the record's heartbeat to go by,
        # so wait until one came after the member started.
        (record,) = state.locate_snapshots_dir(h.root).glob("*/processes")
        wait_until(lambda: record.stat().st_mtime > leaderless_judge.stat().st_mtime)
        subprocess.run(
            ["pkill", "-KILL", "-P", str(hook.pid), "-f", "reap_when_closed"], check=True
        )
        hook.kill()
        hook.communicate(timeout=30)
        assert is_alive(member)
        (tmp_path / "fail").touch()
        h.review()
        wait_until(lambda: not is_alive(member))
    finally:
        hook.kill()


def test_a_finished_review_leaves_no_reaper(h, hanging, monkeypatch):
    monkeypatch.delenv("FAKE_MODE")
    hook = start(["hook", "--host", "claude"], json.dumps({"session_id": "s1", "cwd": str(h.root)}))
    hook.communicate(timeout=60)
    assert hook.returncode == 0
    # The review does not wait for its reaper, which exits as soon as it reads that the review finished.
    wait_until(lambda: list_reapers(state.locate_snapshots_dir(h.root)) == [])
    assert list_leftover_snapshots(h) == []


def test_review_obeys_overall_deadline(h, tmp_path, monkeypatch):
    # The gate takes 2s of the deadline; the rest has to cover cloning a snapshot for each judge and
    # starting them, so that the deadline hits while they run. 2s of that was too little on a loaded
    # node (load average ~14: the judges had not started when the deadline hit), so it has 6s.
    h.write_config('[gate]\nchecks = ["sleep 1", "sleep 1"]\n[review]\ndeadline = 8\n')
    h.pin()
    h.write("src/app.py", WORK)
    pids = tmp_path / "pids"
    monkeypatch.setenv("FAKE_MODE", "spawn")
    monkeypatch.setenv("FAKE_PIDS", str(pids))
    started = time.monotonic()
    outcome = h.review()
    elapsed = time.monotonic() - started
    assert 8 <= elapsed < 8 + procs.GRACE + 3
    assert outcome.kind == loop.BLOCK and outcome.undecided
    assert "deadline of 8s" in outcome.reason
    last = state.read_rounds(h.root)[-1]
    assert (last["kind"], last["cause"]) == ("undecided", "deadline")
    task = load_existing_task(h.root)
    assert (task["status"], task["round"], task["undecided_streak"]) == ("active", 0, 1)
    assert pids.is_file()  # the judges were running when the deadline hit
    assert_all_dead(read_spawned_pids(pids))
    assert list_leftover_snapshots(h) == []


def test_reviewer_cannot_change_refs_or_tree(h, tmp_path):
    meddle = tmp_path / "meddle.sh"
    meddle.write_text(
        "cat > /dev/null\n"
        "echo stash > stashed.txt && git add stashed.txt && git stash -q\n"
        "git tag reviewer-tag && git branch reviewer-branch\n"
        "echo x > meddled.txt && git add -A && git commit -qm meddle\n"
        "git worktree add -q ../elsewhere\n"
        "git push -q origin HEAD:refs/heads/main\n"
        "echo x > src/app.py\n"
        'printf "BLOCKING: 0\\nVERDICT: PASS\\n"\n'
    )
    h.write_config(
        f'[reviewer]\ncommand = ["sh", "{meddle}"]\n[review]\njudges = ["correctness"]\n'
    )
    h.pin()
    h.write("src/app.py", WORK)

    def read_repo_state():
        return [
            # First: the `git status` below may refresh the index itself.
            (h.root / ".git/index").read_bytes(),
            h.run_git("for-each-ref"),
            h.run_git("rev-parse", "HEAD"),
            h.run_git("status", "--porcelain"),
            h.run_git("worktree", "list"),
            h.run_git("stash", "list"),
            (h.root / "src/app.py").read_text(),
        ]

    before = read_repo_state()
    assert h.review().kind == loop.PASS
    assert read_repo_state() == before
    assert len(h.run_git("worktree", "list").splitlines()) == 1


def test_user_post_checkout_hook_not_run(h, tmp_path):
    ran = tmp_path / "hook-ran"
    hook = h.root / ".git/hooks/post-checkout"
    hook.write_text(f"#!/bin/sh\ntouch {ran}\n")
    hook.chmod(0o755)
    h.pin()
    h.write("src/app.py", WORK)
    assert h.review().kind == loop.PASS
    assert not ran.exists()


def test_a_second_review_waits_for_the_first(h):
    h.pin()
    h.write("src/app.py", WORK)
    held, release = threading.Event(), threading.Event()

    def hold_the_lock():
        with state.lock_review(h.root, 5):
            held.set()
            release.wait(10)

    holder = threading.Thread(target=hold_the_lock)
    holder.start()
    assert held.wait(10)
    threading.Timer(1, release.set).start()
    started = time.monotonic()
    outcome = h.review()
    holder.join()
    assert outcome.kind == loop.PASS and time.monotonic() - started >= 1


def test_a_review_kept_waiting_past_its_deadline_is_allowed_unreviewed(h):
    h.write_config("[review]\ndeadline = 1\n")
    h.pin()
    h.write("src/app.py", WORK)
    with state.lock_review(h.root, 5):
        outcome = h.review()
    assert outcome.kind == loop.UNREVIEWED and "(busy)" in outcome.reason
    assert state.read_rounds(h.root)[-1]["why"] == "busy"
    assert h.read_calls() == []


def test_a_repo_that_is_not_opted_in_gets_no_state(tmp_path):
    plain = tmp_path / "plain"
    plain.mkdir()
    subprocess.run(["git", "-C", str(plain), "init", "-q"], check=True)
    (plain / "a.py").write_text("x = 1\n")
    assert loop.run_review(plain, "claude").kind == loop.NOT_APPLICABLE
    assert not state.locate_state_dir(plain).exists()


def test_torn_last_ledger_line_is_ignored_and_cut_off_by_the_next_entry(h):
    h.pin()
    path = state.locate_state_dir(h.root) / "rounds.jsonl"
    with path.open("a", encoding="utf-8") as handle:
        handle.write('{"kind": "rou')  # a write cut off mid-line
    assert [e["kind"] for e in state.read_rounds(h.root)] == ["pin"]
    state.append_round(h.root, {"kind": "resume", "round": 0})
    assert [e["kind"] for e in state.read_rounds(h.root)] == ["pin", "resume"]


@pytest.mark.parametrize(
    ("line", "problem"),
    [
        ('{"kind": "round"}', "round entry: `round` is missing"),
        (
            '{"kind": "round", "round": "1", "score": 0, "findings": []}',
            "`round` is missing or not",
        ),
        ('{"kind": "round", "round": 1, "score": 0, "findings": [{}]}', "a finding lacks"),
        ('{"kind": "bounce", "cause": "gate", "bounce": 1, "findings": 3}', "`findings`"),
        ('{"kind": "pin"}', "pin entry: `base`"),
        ('{"kind": "amend", "reason": 1, "diff": ""}', "amend entry: `reason`"),
        ('{"kind": "reset"}', "reset entry: `head`"),
        ('"text"', "not a JSON object"),
        ("[" * 100000 + "]" * 100000, "RecursionError"),
    ],
)
def test_a_ledger_entry_of_the_wrong_shape_is_a_state_error(h, line, problem):
    h.pin()
    with (state.locate_state_dir(h.root) / "rounds.jsonl").open("a") as handle:
        handle.write(line + "\n")
    with pytest.raises(state.StateError, match=re.escape(problem)):
        state.read_task_rounds(h.root)


def test_ledger_entries_of_an_unknown_kind_or_with_extra_fields_are_read(h):
    h.pin()
    with (state.locate_state_dir(h.root) / "rounds.jsonl").open("a") as handle:
        handle.write('{"kind": "from-a-later-version"}\n{"note": "no kind"}\n')
    state.append_round(h.root, {"kind": "resume", "round": 0, "extra": True})
    assert [e.get("kind") for e in state.read_task_rounds(h.root)] == [
        "from-a-later-version",
        None,
        "resume",
    ]


UTC = re.compile(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ")


def test_pin_ledger_and_reports_carry_utc_timestamps(h):
    h.reply_all(block_reply("crash"))
    task = h.pin()
    assert UTC.fullmatch(task["pinned_at"]) and UTC.fullmatch(
        load_existing_task(h.root)["pinned_at"]
    )
    h.write("src/app.py", WORK)
    outcome = h.review()
    assert outcome.kind == loop.BLOCK
    assert all(UTC.fullmatch(e["at"]) for e in state.read_rounds(h.root))
    last_line = Path(outcome.report_path).read_text(encoding="utf-8").splitlines()[-1]
    assert re.fullmatch(rf"Written {UTC.pattern}\.", last_line)


def test_interrupted_manual_review_exits_non_zero_without_a_traceback(h, hanging):
    review = start(["review", "--repo", str(h.root)])
    wait_until(lambda: are_all_hanging(hanging))
    review.send_signal(signal.SIGINT)
    out, err = review.communicate(timeout=30)
    assert review.returncode == 1 and "Traceback" not in err
    assert "(interrupted)" in out
    assert_all_dead(read_spawned_pids(hanging))
    assert list_leftover_snapshots(h) == []


def test_reviews_that_keep_hitting_the_deadline_escalate(h, tmp_path, monkeypatch):
    # 4s, not 1s: three snapshot clones must be made and the judges started before the deadline hits,
    # or under load no judge gets far enough to leave a pid for the kill check below.
    h.write_config("[review]\ndeadline = 4\n")
    h.pin()
    h.write("src/app.py", WORK)
    monkeypatch.setenv("FAKE_MODE", "spawn")
    monkeypatch.setenv("FAKE_PIDS", str(tmp_path / "pids"))
    outcomes = [h.review() for _ in range(loop.MAX_UNDECIDED)]
    assert [o.kind for o in outcomes] == [loop.BLOCK] * (loop.MAX_UNDECIDED - 1) + [loop.ESCALATE]
    assert load_existing_task(h.root)["status"] == "escalated"
    assert_all_dead(read_spawned_pids(tmp_path / "pids"))


# --- what a judge reports besides findings reaches the human ---

CONFLICT_REPLY = (
    "DESIGN CONFLICT:\n- earlier reviewer wanted MARKERCONFLICT; I object; trade-off\n\n"
    "UNVERIFIED FROM HERE:\n- MARKERUNVERIFIED live run\n\nNON-BLOCKING:\n- MARKERNIT rename it\n\n"
    "BLOCKING: 0\nVERDICT: PASS\n"
)
NOTE_MARKERS = ("MARKERCONFLICT", "MARKERUNVERIFIED", "MARKERNIT", "without an evidenced finding")


def read_state_text(h):
    sd = state.locate_state_dir(h.root)
    return "\n".join(p.read_text(errors="replace") for p in sd.rglob("*") if p.is_file())


def test_design_conflict_reaches_the_human(h):
    h.pin()
    h.write("src/app.py", "changed\n")
    h.reply(
        "correctness",
        "DESIGN CONFLICT:\n- earlier reviewer wanted MARKERCONFLICT; I object; trade-off\n\n"
        "UNVERIFIED FROM HERE:\n- MARKERUNVERIFIED live run\n\nBLOCKING: 0\nVERDICT: PASS\n",
    )
    out = h.review()
    blob = read_state_text(h)
    assert "MARKERCONFLICT" in blob + out.reason + out.note


def test_judge_reports_are_recorded_by_kind_and_shown_in_labelled_groups(h):
    h.pin()
    h.reply("correctness", CONFLICT_REPLY)
    out = h.review()
    assert out.kind == loop.PASS
    kinds = {f.title: f.kind for f in out.findings}
    assert kinds == {
        "earlier reviewer wanted MARKERCONFLICT; I object; trade-off": "design-conflict",
        "MARKERUNVERIFIED live run": "unverified",
        "MARKERNIT rename it": "note",
    }
    assert not any(f.blocking for f in out.findings)
    sd = state.locate_state_dir(h.root)
    round_report = (sd / "reports/round-1.md").read_text()
    assert "Design conflicts" in round_report.split("MARKERCONFLICT")[0]
    assert "Not verifiable from the review copy" in round_report.split("MARKERUNVERIFIED")[0]
    assert "Non-blocking notes:\n- [correctness] MARKERNIT rename it" in round_report
    assert "round-1.correctness.md" in round_report
    assert "MARKERCONFLICT" in out.note and "MARKERUNVERIFIED" in out.note
    assert "MARKERNIT" not in out.note  # an ordinary nit is not for the human's message line
    assert "round-1.correctness.md" in out.note
    assert (sd / "reports/round-1.correctness.md").read_text() == CONFLICT_REPLY
    ledger = [json.loads(line) for line in (sd / "rounds.jsonl").read_text().splitlines()]
    assert {f["kind"] for f in ledger[-1]["findings"]} == {"design-conflict", "unverified", "note"}


def test_a_pass_with_only_ordinary_nits_has_no_note(h):
    h.pin()
    h.reply("craft", "NON-BLOCKING:\n- MARKERNIT rename it\n\nVERDICT: PASS\n")
    out = h.review()
    assert out.kind == loop.PASS and out.note == ""
    assert (
        "- [craft] MARKERNIT rename it"
        in (state.locate_state_dir(h.root) / "reports/round-1.md").read_text()
    )


def test_a_finding_under_non_blocking_is_listed_once(h):
    h.pin()
    h.reply(
        "craft",
        "NON-BLOCKING:\n- plain nit\n- FINDING: bulleted nit\n  Evidence: file: src/app.py:1\n\n"
        "VERDICT: PASS\n",
    )
    out = h.review()
    assert sorted(f.title for f in out.findings) == ["bulleted nit", "plain nit"]
    text = (state.locate_state_dir(h.root) / "reports/round-1.md").read_text()
    assert text.count("bulleted nit") == 1


def test_a_conflict_from_a_blocked_round_is_in_the_pass_note(h):
    h.pin()
    h.reply("correctness", CONFLICT_REPLY.replace("VERDICT: PASS", "") + block_reply("crash"))
    assert h.review().kind == loop.BLOCK
    h.reply("correctness", "VERDICT: PASS\n")
    out = h.review()
    assert out.kind == loop.PASS
    assert "MARKERCONFLICT" in out.note and "(round 1)" in out.note
    # unverified claims are the last round's only
    assert "MARKERUNVERIFIED" not in out.note
    assert out.note.count("MARKERCONFLICT") == 1


def test_a_conflict_repeated_every_round_is_listed_once(h):
    h.pin()
    h.reply("correctness", CONFLICT_REPLY.replace("VERDICT: PASS", "") + block_reply("crash"))
    h.review()
    h.reply("correctness", CONFLICT_REPLY)
    out = h.review()
    assert out.note.count("MARKERCONFLICT") == 1


def assert_every_state_path_exists(text, state_dir):
    """Assert that every `.md` path under `state_dir` that `text` mentions is a file."""
    paths = re.findall(re.escape(str(state_dir)) + r"[^\s\"'`)\]]*\.md", text)
    assert paths, f"no state path in {text!r}"
    for path in paths:
        assert Path(path).is_file(), f"{path} is mentioned but does not exist"


def test_the_escalation_report_and_message_carry_the_conflict(h):
    h.pin()
    h.reply("craft", CONFLICT_REPLY)
    kinds = []
    for titles in [("a1", "a2"), ("b1",), ("c1", "c2", "c3")]:
        h.reply("correctness", block_reply(*titles))
        out = h.review()
        kinds.append(out.kind)
    assert kinds == [loop.BLOCK, loop.BLOCK, loop.ESCALATE]
    assert "MARKERCONFLICT" in out.note and "MARKERUNVERIFIED" in out.note
    assert "MARKERCONFLICT" in (state.locate_state_dir(h.root) / "ESCALATION.md").read_text()
    assert "MARKERCONFLICT" in out.reason
    state_dir = state.locate_state_dir(h.root)
    escalation = (state_dir / "ESCALATION.md").read_text()
    for text in (out.reason, out.note, escalation):
        assert_every_state_path_exists(text, state_dir)


def test_every_path_a_decided_round_mentions_exists(h):
    h.write_config("[review]\nmax_rounds = 1\n")
    h.pin()
    state_dir = state.locate_state_dir(h.root)
    h.reply("correctness", block_reply("crash"))
    out = h.review()  # the cap at round 1 with no trend
    assert out.kind == loop.ESCALATE
    report_text = (state_dir / "reports/round-1.md").read_text()
    assert "Fix these, then stop again." not in report_text
    assert f"The loop escalated; see {state_dir / 'ESCALATION.md'}." in report_text
    assert_every_state_path_exists(report_text, state_dir)


def test_every_path_a_block_and_a_pass_mention_exists(h):
    h.pin()
    state_dir = state.locate_state_dir(h.root)
    h.reply("correctness", block_reply("crash"))
    blocked = h.review()
    assert blocked.kind == loop.BLOCK
    assert_every_state_path_exists(blocked.reason, state_dir)
    h.reply(
        "correctness", "UNVERIFIED FROM HERE:\n- MARKERUNVERIFIED\n\nBLOCKING: 0\nVERDICT: PASS\n"
    )
    h.write("src/app.py", "changed\n")
    passed = h.review()
    assert passed.kind == loop.PASS
    assert_every_state_path_exists(passed.note, state_dir)


def test_fail_without_evidence_still_passes_and_the_note_names_the_judge(h):
    h.pin()
    h.reply("craft", "It is bad, I feel.\n\nVERDICT: FAIL\n")
    out = h.review()
    assert out.kind == loop.PASS and load_existing_task(h.root)["scores"] == [0]
    assert "craft" in out.note and "without an evidenced finding" in out.note
    assert [f.kind for f in out.findings] == ["unevidenced-fail"]


def test_a_flood_of_unverified_lines_gives_a_bounded_note(h):
    h.pin()
    lines = "".join(f"- U{i:03d} {'x' * 1000}\n" for i in range(200))
    h.reply("correctness", f"UNVERIFIED FROM HERE:\n{lines}\nBLOCKING: 0\nVERDICT: PASS\n")
    out = h.review()
    assert out.kind == loop.PASS
    assert out.note.count("U0") + out.note.count("U1") == report.MAX_NOTE_ITEMS
    assert "190 more" in out.note and "round-1.md" in out.note
    assert len(out.note) < 10 * 400 + 2000


@pytest.mark.parametrize("heading", ["DESIGN CONFLICT:", "UNVERIFIED FROM HERE:", "NON-BLOCKING:"])
def test_every_heading_a_judge_is_told_to_use_is_recorded_not_dropped(h, heading):
    h.pin()
    h.reply("correctness", block_reply("crash"))
    h.review()
    h.reply("correctness", "VERDICT: PASS\n")
    h.review()
    prompts = [c["prompt"] for c in h.read_calls()[-3:]]
    assert any(heading in p for p in prompts), heading
    h.write("src/app.py", "changed again\n")
    h.reply("correctness", f"{heading}\n- MARKERHEADING\n\nBLOCKING: 0\nVERDICT: PASS\n")
    out = h.review()
    reported = [f for f in out.findings if f.title == "MARKERHEADING"]
    assert reported and reported[0].kind != "finding" and not reported[0].blocking


@pytest.mark.parametrize("policy", ["must-rule", "always", "never"])
def test_the_sections_do_not_change_the_verdict_or_the_score(h, policy):
    h.write_config(f'[review]\ncraft_blocking = "{policy}"\n')
    h.pin()
    h.reply("craft", block_reply("crash"))
    h.reply("correctness", block_reply("crash"))
    alone = h.review()
    extras = "DESIGN CONFLICT:\n- c\n\nUNVERIFIED FROM HERE:\n- u\n\nNON-BLOCKING:\n- n\n\n"
    h.write("src/app.py", "changed\n")
    h.reply("craft", extras + block_reply("crash"))
    h.reply("correctness", extras + block_reply("crash"))
    with_sections = h.review()
    assert alone.kind == with_sections.kind
    assert [f.title for f in alone.findings if f.blocking] == [
        f.title for f in with_sections.findings if f.blocking
    ]
    scores = load_existing_task(h.root)["scores"]
    assert scores[0] == scores[1]


def test_round_two_prompts_carry_none_of_the_notes(h):
    h.pin()
    h.reply("correctness", CONFLICT_REPLY.replace("VERDICT: PASS", "") + block_reply("crash"))
    h.reply("craft", "VERDICT: FAIL\n")
    h.review()
    h.reply("correctness", "VERDICT: PASS\n")
    h.review()
    for call in h.read_calls()[-3:]:
        for marker in NOTE_MARKERS:
            assert marker not in call["prompt"], (call["judge"], marker)


def test_a_judge_with_only_notes_is_not_an_earlier_requirement(h):
    h.pin()
    h.reply("correctness", block_reply("crash"))
    h.reply("craft", CONFLICT_REPLY)
    h.review()
    h.reply("correctness", "VERDICT: PASS\n")
    h.review()
    prompt = next(c["prompt"] for c in h.read_calls()[-3:] if c["judge"] == "completeness")
    assert "Round 1, craft reviewer" not in prompt


def test_a_ledger_entry_without_kind_loads_and_renders(h):
    h.pin()
    h.reply("correctness", block_reply("crash"))
    h.review()
    ledger = state.locate_state_dir(h.root) / "rounds.jsonl"
    entries = [json.loads(line) for line in ledger.read_text().splitlines()]
    for entry in entries:
        for f in entry.get("findings", []):
            del f["kind"]
    ledger.write_text("".join(json.dumps(e) + "\n" for e in entries))
    h.reply("correctness", "VERDICT: PASS\n")
    out = h.review()
    assert out.kind == loop.PASS
    assert (
        "crash"
        in h.read_calls()[-3]["prompt"]
        + h.read_calls()[-2]["prompt"]
        + h.read_calls()[-1]["prompt"]
    )
    assert report.render_judge_notes(entries) == ""
