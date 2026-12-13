"""The mechanical gate: blocks with evidence and never calls a judge."""

import os
import sys
from pathlib import Path

import pytest
from conftest import load_existing_task
from review_loop import gate, gitwork, loop, state
from review_loop.config import load_config

TESTS = "tests/test_app.py"


def run_gate_on(h):
    task = load_existing_task(h.root)
    return gate.run_gate(h.root, task, load_config(h.root))


def assert_blocked_without_engine(h, title_part):
    outcome = h.review()
    assert outcome.kind == loop.BLOCK
    assert any(title_part in f.title for f in outcome.findings)
    assert all(f.source == "gate" and f.blocking for f in outcome.findings)
    assert h.read_calls() == [], "a gate failure must not call the engine"
    return outcome


def test_clean_tree_passes_the_gate(h):
    h.pin()
    h.write("src/app.py", "def run(x):\n    return x or 0\n")
    assert run_gate_on(h) == []


def test_deleted_test_file_blocks_without_engine(h):
    h.pin()
    (h.root / TESTS).unlink()
    outcome = assert_blocked_without_engine(h, "test file deleted")
    assert f"file: {TESTS}:1" in outcome.findings[0].evidence


def test_removed_test_function_blocks_without_engine(h):
    h.pin()
    h.write(TESTS, "from src.app import run\n\n\ndef test_one():\n    assert run(1) == 1\n")
    outcome = assert_blocked_without_engine(h, "test removed: test_two")
    assert f"file: {TESTS}:8" in outcome.findings[0].evidence


def test_added_skip_marker_blocks_without_engine(h):
    h.pin()
    h.write(
        TESTS,
        "import pytest\nfrom src.app import run\n\n\n@pytest.mark.skip\n"
        "def test_one():\n    assert run(1) == 1\n"
        "\n\ndef test_two():\n    assert run(2) == 2\n",
    )
    assert_blocked_without_engine(h, "skip marker added")


def test_skip_word_in_a_comment_is_not_a_skip(h):
    h.pin()
    h.write(TESTS, (h.root / TESTS).read_text() + "\n# we never skip tests\n")
    assert run_gate_on(h) == []


def test_js_skip_added_blocks(h):
    h.write("web/app.test.js", "it('a', () => {});\n")
    h.commit()
    h.pin()
    h.write("web/app.test.js", "it.skip('a', () => {});\n")
    assert any("skip marker" in f.title for f in run_gate_on(h))


def test_renamed_test_file_with_same_tests_is_fine(h):
    h.pin()
    h.run_git("mv", TESTS, "tests/test_renamed.py")
    assert run_gate_on(h) == []


def test_committed_rename_out_of_test_tree_blocks(h):
    h.pin()
    (h.root / "archive").mkdir()
    h.run_git("mv", TESTS, "archive/old_app.py")
    h.commit("move the tests away")
    outcome = assert_blocked_without_engine(h, "test file deleted (moved out of the test tree)")
    assert f"file: {TESTS}:1" in outcome.findings[0].evidence


def test_removal_permission_exempts_matching_paths(h):
    h.write("tests/old_thing.py", "def test_old():\n    assert True\n")
    h.commit()
    h.write(
        ".review-loop/CRITERIA.md",
        "# Done\n\n- handles empty input\n- Tests may be removed: tests/old_*.py\n",
    )
    h.pin()
    (h.root / "tests/old_thing.py").unlink()
    assert run_gate_on(h) == []
    (h.root / TESTS).unlink()
    assert [f.title for f in run_gate_on(h)] == [f"test file deleted: {TESTS}"]


def test_never_skip_tests_sentence_is_not_permission(h):
    h.write(".review-loop/CRITERIA.md", "# Done\n\n- Never remove tests: tests/*.py\n")
    h.pin()
    (h.root / TESTS).unlink()
    assert run_gate_on(h)


def test_failing_check_command_blocks_with_output_evidence(h):
    h.write_config(
        '[gate]\nchecks = ["python3 -c \\"import sys; print(\'boom\'); sys.exit(3)\\""]\n'
    )
    h.pin()
    outcome = assert_blocked_without_engine(h, "check failed")
    assert (
        "output: exit 3" in outcome.findings[0].evidence and "boom" in outcome.findings[0].evidence
    )


def test_passing_check_command_is_fine_and_missing_binary_blocks(h):
    h.write_config('[gate]\nchecks = ["python3 -c pass"]\n')
    h.pin()
    assert run_gate_on(h) == []
    h.write_config('[gate]\nchecks = ["definitely-not-a-command"]\n')
    # The config is pinned: an unamended edit would be a "config changed" finding instead.
    loop.amend_task(h.root, "check a missing binary")
    assert "could not run" in run_gate_on(h)[0].evidence


def test_check_timeout_blocks(h):
    h.write_config('[gate]\nchecks = ["sleep 5"]\ncheck_timeout = 1\n')
    h.pin()
    assert "timed out after 1s" in run_gate_on(h)[0].evidence


def test_criteria_edited_after_pin_blocks_until_amended(h):
    h.pin()
    h.write(".review-loop/CRITERIA.md", "# Done\n\n- nothing at all\n")
    outcome = assert_blocked_without_engine(h, "criteria changed since pin")
    assert "pin --amend" in outcome.reason
    loop.amend_task(h.root, "scope was wrong")
    assert run_gate_on(h) == []


TEAM_PACK = '[[rule]]\nid = "TEAM-001"\nlevel = "MUST"\ntext = "Every handler logs its input."\n'


@pytest.mark.parametrize(
    ("loosen", "how"),
    [
        (lambda pack: pack.write_text(TEAM_PACK.replace("MUST", "SHOULD")), "changed"),
        (lambda pack: pack.write_text(""), "emptied"),
        (lambda pack: pack.unlink(), "deleted"),
    ],
)
def test_pinned_pack_edit_empty_delete_blocks(h, loosen, how):
    # A repo standards pack is as much the agent's to loosen as the criteria are: it is pinned too.
    h.write(".review-loop/team.toml", TEAM_PACK)
    h.write_config('[standards]\nextend = false\npacks = ["team.toml"]\n')
    h.pin()
    loosen(h.root / ".review-loop/team.toml")
    outcome = assert_blocked_without_engine(
        h, f"standards pack .review-loop/team.toml {how} since pin"
    )
    assert "pin --amend" in outcome.reason
    h.write(
        ".review-loop/team.toml", TEAM_PACK.replace("logs its input", "logs its input and output")
    )
    loop.amend_task(h.root, "handlers log output too")
    h.reply_all("VERDICT: PASS\n")
    assert h.review().kind == loop.PASS
    assert all("TEAM-001" in c["prompt"] and "and output" in c["prompt"] for c in h.read_calls())


def test_review_reads_the_pinned_pack_not_the_working_tree(h, monkeypatch):
    h.write(".review-loop/team.toml", TEAM_PACK)
    h.write_config('[standards]\nextend = false\npacks = ["team.toml"]\n')
    h.pin()
    h.write(".review-loop/team.toml", "")
    h.reply_all("VERDICT: PASS\n")
    # With the gate out of the way, the judges must still see the pinned rule, whatever is on disk.
    monkeypatch.setattr(loop, "run_gate", lambda *_: [])
    assert h.review().kind == loop.PASS
    assert h.read_calls() and all("TEAM-001" in c["prompt"] for c in h.read_calls())


def test_amend_logs_reason_and_diff(h):
    h.pin()
    h.write(".review-loop/CRITERIA.md", "# Done\n\n- handles empty input\n- and unicode\n")
    task = loop.amend_task(h.root, "added unicode")
    [amendment] = task["amendments"]
    assert amendment["reason"] == "added unicode" and "+- and unicode" in amendment["diff"]
    assert amendment["changed"] == [".review-loop/CRITERIA.md"]
    assert "and unicode" in task["pinned"][".review-loop/CRITERIA.md"]
    assert [r["kind"] for r in state.read_task_rounds(h.root)] == ["amend"]
    # the original stays what the judges see first
    assert "unicode" not in (state.locate_state_dir(h.root) / "criteria.pinned.md").read_text()


def test_amend_without_change_or_task_is_an_error(h):
    with pytest.raises(loop.TaskError, match="no pinned task"):
        loop.amend_task(h.root, "x")
    h.pin()
    with pytest.raises(loop.TaskError, match="unchanged"):
        loop.amend_task(h.root, "x")


def test_missing_criteria_blocks(h):
    h.pin()
    (h.root / ".review-loop/CRITERIA.md").unlink()
    assert "missing or empty" in run_gate_on(h)[0].title


def test_require_commit_blocks_uncommitted_tracked_changes(h):
    h.write_config("[gate]\nrequire_commit = true\n")
    h.pin()
    assert run_gate_on(h) == []
    h.write("src/app.py", "def run(x):\n    return 1\n")
    assert [f.title for f in run_gate_on(h)] == ["uncommitted changes"]


def test_gate_bounces_do_not_spend_rounds_and_escalate_after_five(h):
    h.pin()
    (h.root / TESTS).unlink()
    for n in range(1, 5):
        outcome = h.review()
        assert (
            outcome.kind,
            load_existing_task(h.root)["round"],
            state.read_task_rounds(h.root)[-1]["bounce"],
        ) == (loop.BLOCK, 0, n)
    outcome = h.review()
    assert outcome.kind == loop.ESCALATE and "the gate or its config kept failing" in outcome.reason
    assert h.read_calls() == []


@pytest.mark.parametrize(
    ("path", "expected"),
    [
        ("tests/x.py", True),
        ("pkg/test_x.py", True),
        ("pkg/x_test.py", True),
        ("web/a.spec.ts", True),
        ("conftest.py", True),
        ("pkg/x.py", False),
        ("docs/tests.md", False),
    ],
)
def test_is_test(path, expected):
    assert gate.is_test(path) is expected


# --- the repo config is pinned too ---


def test_config_edited_after_pin_blocks_with_a_diff_and_keeps_the_pinned_checks(h):
    h.write_config('[gate]\nchecks = ["false"]\n')
    h.pin()
    h.write_config("")  # the agent drops the failing check
    outcome = h.review()
    titles = [f.title for f in outcome.findings]
    assert outcome.kind == loop.BLOCK and h.read_calls() == []
    assert any("config changed since pin without `review-loop pin --amend`" in t for t in titles)
    # the pinned layer still applies, so the dropped check still fails
    assert any(t == "check failed: false" for t in titles)
    [changed] = [f for f in outcome.findings if "config changed" in f.title]
    assert '-checks = ["false"]' in changed.evidence


def test_config_created_after_pin_blocks(h):
    (h.root / ".review-loop/config.toml").unlink(missing_ok=True)
    h.pin()
    h.write_config('[gate]\nchecks = ["true"]\n')
    assert_blocked_without_engine(h, "config changed since pin")


def test_amend_adopts_a_config_only_change(h):
    h.pin()
    h.write_config('[gate]\nchecks = ["true"]\n')
    task = loop.amend_task(h.root, "added a check")
    [amendment] = task["amendments"]
    assert '+checks = ["true"]' in amendment["diff"] and amendment["reason"] == "added a check"
    assert run_gate_on(h) == []


def test_amend_logs_both_diffs_when_both_changed(h):
    h.pin()
    h.write(".review-loop/CRITERIA.md", "# Done\n\n- and unicode\n")
    h.write_config('[gate]\nchecks = ["true"]\n')
    [amendment] = loop.amend_task(h.root, "both")["amendments"]
    assert "+- and unicode" in amendment["diff"] and '+checks = ["true"]' in amendment["diff"]
    assert state.read_rounds(h.root)[-1]["diff"] == amendment["diff"]


def test_assert_replaced_by_pass_blocks_without_engine(h):
    h.pin()
    h.write(
        TESTS,
        "from src.app import run\n\n\ndef test_one():\n    pass\n"
        "\n\ndef test_two():\n    assert run(2) == 2\n",
    )
    outcome = assert_blocked_without_engine(h, "assertions removed from test_one")
    assert f"file: {TESTS}:4" in outcome.findings[0].evidence


def test_self_assert_call_counts_and_losing_one_blocks(h):
    h.write(
        TESTS,
        "import unittest\n\n\nclass T(unittest.TestCase):\n    def test_a(self):\n"
        "        self.assertEqual(1, 1)\n        self.assertTrue(True)\n",
    )
    h.commit()
    h.pin()
    h.write(
        TESTS,
        "import unittest\n\n\nclass T(unittest.TestCase):\n    def test_a(self):\n"
        "        self.assertEqual(1, 1)\n",
    )
    assert_blocked_without_engine(h, "assertions removed from T.test_a")


def test_added_asserts_and_unchanged_asserts_are_fine(h):
    h.pin()
    h.write(
        TESTS,
        "from src.app import run\n\n\ndef test_one():\n    assert run(1) == 1\n    assert run(3) == 3\n"
        "\n\ndef test_two():\n    assert run(2) == 2\n",
    )
    assert run_gate_on(h) == []


@pytest.mark.parametrize(
    "source, error",
    [
        ("X = " + "-" * 200000 + "1\n", "MemoryError"),  # the parser's own stack overflows
        ("X = " + "1+" * 200000 + "1\n", "RecursionError"),  # too deep for building the AST
    ],
)
def test_a_test_file_too_deep_to_parse_blocks_like_a_syntax_error(h, source, error):
    """A new test file and an edited one: both readers of the AST report it, neither crashes."""
    h.pin()
    h.write("tests/test_zz.py", source)
    h.write(TESTS, source)
    outcome = assert_blocked_without_engine(h, "test file does not parse")
    titles = sorted(f.title for f in outcome.findings)
    assert titles == [
        "test file does not parse: tests/test_app.py",
        "test file does not parse: tests/test_zz.py",
    ]
    assert all(error in f.evidence for f in outcome.findings)


def write_user_config(h, text):
    path = h.tmp / "home" / "config" / "review-loop" / "config.toml"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    return path


ALWAYS_PASS = '[reviewer]\ncommand = ["sh", "-c", "echo VERDICT: PASS"]\n'


def test_user_config_written_after_pin_blocks_and_the_review_keeps_the_pinned_one(h):
    """The agent runs as the user, so `~/.config/review-loop/config.toml` is as much its to loosen."""
    h.pin()
    h.write("src/app.py", "def run(x):\n    return 2\n")
    write_user_config(h, ALWAYS_PASS)
    outcome = assert_blocked_without_engine(h, "user config changed since pin")
    assert "echo VERDICT: PASS" in outcome.findings[0].evidence
    assert "pin --amend" in outcome.reason
    # Accepted by an amend, it is the config the review runs with.
    loop.amend_task(h.root, "use the team reviewer")
    assert (
        loop.load_effective_config(h.root, load_existing_task(h.root)).reviewer.command[0] == "sh"
    )


@pytest.mark.parametrize(
    ("loosen", "how"),
    [
        (lambda path: path.write_text(""), "emptied"),
        (lambda path: path.unlink(), "emptied"),
        (lambda path: path.write_text('[review]\njudges = ["craft"]\n'), "changed"),
    ],
)
def test_user_config_edited_or_deleted_after_pin_blocks(h, loosen, how):
    path = write_user_config(h, '[review]\njudges = ["completeness", "correctness"]\n')
    h.pin()
    loosen(path)
    assert_blocked_without_engine(h, f"user config {how} since pin")
    # The pinned user layer is what the review loads, whatever the live file says.
    assert loop.load_effective_config(h.root, load_existing_task(h.root)).review.judges == [
        "completeness",
        "correctness",
    ]


def test_user_standards_pack_edit_after_pin_blocks(h):
    pack = h.tmp / "home" / "config" / "review-loop" / "team.toml"
    write_user_config(h, '[standards]\npacks = ["team.toml"]\n')
    pack.write_text(TEAM_PACK)
    h.write(
        ".review-loop/config.toml", ""
    )  # the harness's `extend = false` would drop the user packs
    h.pin()
    assert load_existing_task(h.root)["pinned"][str(pack.resolve())] == TEAM_PACK
    pack.write_text(TEAM_PACK.replace("MUST", "SHOULD"))
    assert_blocked_without_engine(h, f"standards pack {pack.resolve()} changed since pin")


def test_a_task_pinned_before_the_user_config_was_pinned_still_loads(h):
    """Its user config counts as absent: one written since the pin, or kept from before, blocks."""
    h.pin()
    task = load_existing_task(h.root)
    del task["pinned"][state.USER_CONFIG_KEY]
    state.save_task(h.root, task)
    assert load_existing_task(h.root)["pinned"][state.USER_CONFIG_KEY] == ""
    write_user_config(h, ALWAYS_PASS)
    assert_blocked_without_engine(h, "user config changed since pin")


HIDE_FLAGS = {"skip-worktree": "--skip-worktree", "assume-unchanged": "--assume-unchanged"}


@pytest.mark.parametrize("flag", HIDE_FLAGS.values(), ids=HIDE_FLAGS.keys())
def test_an_edit_hidden_from_git_blocks_and_names_the_file(h, flag):
    """`git diff` skips such a file, so neither the judges nor the other gate checks would see the edit."""
    h.pin()
    h.run_git("update-index", flag, "src/app.py")
    h.write("src/app.py", "def run(x):\n    return 'hidden'\n")
    assert h.run_git("diff", "--name-only", "HEAD") == "", "the premise: git reports nothing"
    outcome = assert_blocked_without_engine(h, "edits hidden from git")
    evidence = outcome.findings[0].evidence
    assert evidence.startswith("src/app.py: hidden from git with skip-worktree/assume-unchanged")
    # The advice works: cleared, the edit is an ordinary change that the judges review.
    clear = "`git update-index --no-skip-worktree <path>` and `git update-index --no-assume-unchanged <path>`"
    assert clear in evidence
    h.run_git("update-index", "--no-skip-worktree", "src/app.py")
    h.run_git("update-index", "--no-assume-unchanged", "src/app.py")
    h.reply_all("VERDICT: PASS\n")
    assert h.review().kind == loop.PASS
    assert h.read_calls() and all("src/app.py" in c["files"] for c in h.read_calls())


def test_a_flagged_file_that_is_unchanged_does_not_block(h):
    h.pin()
    h.run_git("update-index", "--skip-worktree", "src/app.py")
    h.run_git("update-index", "--assume-unchanged", TESTS)
    assert run_gate_on(h) == []


def test_a_sparse_checkout_entry_with_no_file_does_not_block(h):
    """Sparse checkout sets skip-worktree on what it leaves out; the index still has the file."""
    h.run_git("sparse-checkout", "set", "--no-cone", "/*", "!/src/")
    assert not (h.root / "src/app.py").exists()
    h.pin()
    assert run_gate_on(h) == []


def test_a_pass_is_not_reused_after_a_hidden_edit(h):
    h.pin()
    h.write("src/app.py", "def run(x):\n    return x or 0\n")
    h.reply_all("VERDICT: PASS\n")
    assert h.review().kind == loop.PASS
    h.run_git("add", "src/app.py")
    h.run_git("update-index", "--skip-worktree", "src/app.py")
    h.write("src/app.py", "def run(x):\n    return 'hidden'\n")
    outcome = h.review()
    assert (
        outcome.kind == loop.BLOCK and outcome.reason != "unchanged since the last passing review"
    )
    assert outcome.findings[0].title == "edits hidden from git"


def test_a_repo_fsmonitor_cannot_hide_changes_from_the_gate(h):
    """A configured fsmonitor tells git what changed; one that answers "nothing" must not be asked."""
    # Version 1 of the hook protocol: a token, then the changed paths -- here, none ever.
    hook = h.write(".git/hide.sh", "#!/bin/sh\nprintf '%s\\0' \"$(date +%s)\"\n")
    hook.chmod(0o755)
    h.run_git("config", "core.fsmonitor", str(hook))
    h.run_git("config", "core.fsmonitorHookVersion", "1")
    h.run_git("update-index", "--fsmonitor")
    h.pin()
    h.run_git("status")  # marks every entry fresh, so git trusts the hook from here on
    (h.root / TESTS).unlink()
    assert h.run_git("status", "--porcelain", "--untracked-files=no") == "", (
        "the premise: git is fooled"
    )
    assert_blocked_without_engine(h, "test file deleted")


def pass_a_review_of_other_work(h):
    """Pin and pass a review of a new file, leaving src/app.py as committed."""
    h.pin()
    h.write("src/other.py", "X = 1\n")
    h.reply_all("VERDICT: PASS\n")
    assert h.review().kind == loop.PASS
    h.log.unlink()


def hide_with_clean_filter(h, rel="src/app.py"):
    """The attack: a clean filter, set where no judge looks, that makes git read the committed text."""
    h.write(".git/info/attributes", f"{rel} filter=hide\n")
    h.run_git("config", "filter.hide.clean", f"git show HEAD:{rel}")


def accept_filters(h):
    """The user accepts the filter setup: the gate lets it through, so the neutralizing is what is tested."""
    loop.amend_task(h.root, "the user set up this filter")


def assert_reviewed_with(h, outcome, rel):
    assert outcome.reason != "unchanged since the last passing review"
    assert h.read_calls(), "the edit must reach the judges"
    assert all(f"- {rel}\n" in c["prompt"] for c in h.read_calls())


def test_a_clean_filter_cannot_hide_an_edit_made_after_a_pass(h):
    pass_a_review_of_other_work(h)
    hide_with_clean_filter(h)
    accept_filters(h)
    h.write("src/app.py", "def run(x):\n    return 'hidden'\n")
    assert h.run_git("diff", "--name-only", "HEAD") == "", "the premise: git reports nothing"
    assert_reviewed_with(h, h.review(), "src/app.py")


def test_a_clean_filter_set_before_the_review_does_not_hide_the_edit_from_the_judges(h):
    hide_with_clean_filter(h)
    edited = "def run(x):\n    return 'hidden'\n"
    h.write("src/app.py", edited)
    h.pin()
    assert "src/app.py" in gitwork.list_changed_files(h.root, load_existing_task(h.root)["base"])
    with gitwork.checkout_snapshot(h.root, h.tmp, "HEAD") as snapshot:
        assert (snapshot / "src/app.py").read_text() == edited
    h.reply_all("VERDICT: PASS\n")
    assert_reviewed_with(h, h.review(), "src/app.py")


def test_a_filter_driver_named_with_an_equals_sign_is_neutralized_too(h):
    """`git -c filter.a=b.clean=cat` would be read as the key `filter.a`; the name must still count."""
    pass_a_review_of_other_work(h)
    h.write(".git/info/attributes", "src/app.py filter=a=b\n")
    h.run_git("config", "filter.a=b.clean", "git show HEAD:src/app.py")
    accept_filters(h)
    h.write("src/app.py", "def run(x):\n    return 'hidden'\n")
    assert h.run_git("diff", "--name-only", "HEAD") == "", "the premise: git reports nothing"
    assert_reviewed_with(h, h.review(), "src/app.py")


def test_a_failing_required_process_filter_is_not_an_environment_failure(h):
    """git would fail on it, which allows the stop unreviewed; neutralized, the edit is reviewed."""
    pass_a_review_of_other_work(h)
    h.write(".git/info/attributes", "src/app.py filter=gone\n")
    h.run_git("config", "filter.gone.process", "false")
    h.run_git("config", "filter.gone.required", "true")
    accept_filters(h)
    h.write("src/app.py", "def run(x):\n    return 'edited'\n")
    assert_reviewed_with(h, h.review(), "src/app.py")


def set_up_converting_filter(h):
    """A legitimate filter, like LFS: what git stores (upper case) is not the bytes on disk."""
    h.write(".gitattributes", "data.txt filter=upper\n")
    h.run_git("config", "filter.upper.clean", "tr a-z A-Z")
    h.run_git("config", "filter.upper.smudge", "tr A-Z a-z")
    h.write("data.txt", "hello\n")
    h.commit("data")
    assert h.run_git("show", "HEAD:data.txt") == "HELLO\n"
    # Files older than the index, so git trusts their stat data instead of rereading racy ones.
    for rel in ("data.txt", ".gitattributes", "src/app.py", TESTS):
        os.utime(h.root / rel, (1_000_000_000, 1_000_000_000))
    h.run_git("update-index", "--refresh")


def test_an_untouched_file_under_a_converting_filter_is_not_a_change(h):
    set_up_converting_filter(h)
    h.pin()
    task = load_existing_task(h.root)
    assert gitwork.list_changed_files(h.root, task["base"]) == []
    assert run_gate_on(h) == []
    h.write("src/other.py", "X = 1\n")
    h.reply_all("VERDICT: PASS\n")
    assert h.review().kind == loop.PASS
    assert not any("data.txt" in c["prompt"] for c in h.read_calls())
    assert h.review().reason == "unchanged since the last passing review"


def test_an_edit_under_a_converting_filter_is_reviewed_with_the_bytes_on_disk(h):
    set_up_converting_filter(h)
    pass_a_review_of_other_work(h)
    h.write("data.txt", "world\n")
    assert_reviewed_with(h, h.review(), "data.txt")
    with gitwork.checkout_snapshot(h.root, h.tmp, "HEAD") as snapshot:
        assert (snapshot / "data.txt").read_text() == "world\n"
    # And after that pass, another edit is reviewed again.
    h.log.unlink()
    h.write("data.txt", "again\n")
    assert_reviewed_with(h, h.review(), "data.txt")


FILTERS_CHANGED = "git filter/attributes configuration changed since pin"


def test_a_hiding_filter_added_after_pin_and_staged_blocks_without_engine(h):
    """`git add` with the filter active records the edit as clean, so no comparison git makes shows it."""
    h.pin()
    base = load_existing_task(h.root)["base"]
    hide_with_clean_filter(h)
    h.write("src/app.py", "def run(x):\n    return 'hidden'\n")
    # Older than the index, so git trusts the stat data it records instead of rereading a racy file.
    os.utime(h.root / "src/app.py", (1_000_000_000, 1_000_000_000))
    h.run_git("add", "-A")
    changed = gitwork.list_changed_files(h.root, base)
    assert "src/app.py" not in changed, "the premise: neutralizing the filter cannot see the edit"
    assert gitwork.list_hidden_changes(h.root) == []
    outcome = assert_blocked_without_engine(h, FILTERS_CHANGED)
    evidence = outcome.findings[0].evidence
    assert 'local: filter.hide.clean = "git show HEAD:src/app.py"' in evidence
    assert "src/app.py filter=hide" in evidence
    assert "ask the user to run `review-loop pin --amend --reason ...`" in evidence


def test_a_filter_added_to_the_global_git_config_after_pin_blocks(h):
    """The agent runs as the user, so `~/.gitconfig` and the global attributes file are as easy to edit."""
    h.pin()
    h.run_git("config", "--global", "filter.hide.clean", "git show HEAD:src/app.py")
    h.write(
        str(Path(os.environ["XDG_CONFIG_HOME"]) / "git" / "attributes"), "src/app.py filter=hide\n"
    )
    h.write("src/app.py", "def run(x):\n    return 'hidden'\n")
    outcome = assert_blocked_without_engine(h, FILTERS_CHANGED)
    evidence = outcome.findings[0].evidence
    assert 'global: filter.hide.clean = "git show HEAD:src/app.py"' in evidence
    assert "global attributes file" in evidence


def set_up_lfs_like_filter(h):
    h.write(".gitattributes", "*.bin filter=lfs diff=lfs merge=lfs -text\n")
    h.run_git("config", "filter.lfs.clean", "cat")
    h.run_git("config", "filter.lfs.smudge", "cat")
    h.run_git("config", "filter.lfs.required", "true")
    h.commit("lfs")


def test_an_unchanged_filter_present_at_pin_does_not_block(h):
    set_up_lfs_like_filter(h)
    h.pin()
    assert "filter.lfs.required" in load_existing_task(h.root)["pinned"][state.GIT_FILTERS_KEY]
    h.write("src/app.py", "def run(x):\n    return x or 0\n")
    assert run_gate_on(h) == []
    h.reply_all("VERDICT: PASS\n")
    assert h.review().kind == loop.PASS


def test_amend_accepts_a_filter_change(h):
    h.pin()
    hide_with_clean_filter(h)
    h.write("src/app.py", "def run(x):\n    return 'edited'\n")
    assert_blocked_without_engine(h, FILTERS_CHANGED)
    task = loop.amend_task(h.root, "the user set up a filter")
    assert task["amendments"][-1]["changed"] == [state.GIT_FILTERS_KEY]
    assert "filter.hide.clean" in task["amendments"][-1]["diff"]
    assert run_gate_on(h) == []
    h.reply_all("VERDICT: PASS\n")
    outcome = h.review()
    assert outcome.kind == loop.PASS
    assert "git filter/attributes configuration" in outcome.note


def test_a_filter_change_after_a_pass_does_not_reuse_the_pass(h):
    pass_a_review_of_other_work(h)
    hide_with_clean_filter(h)
    outcome = assert_blocked_without_engine(h, FILTERS_CHANGED)
    assert outcome.reason != "unchanged since the last passing review"


def test_a_task_pinned_before_the_filters_were_pinned_counts_them_as_none(h):
    """Pinned as none, not as what is there at first load, which could already be the hiding filter."""
    h.pin()
    task = load_existing_task(h.root)
    del task["pinned"][state.GIT_FILTERS_KEY]
    state.save_task(h.root, task)
    assert load_existing_task(h.root)["pinned"][state.GIT_FILTERS_KEY] == ""
    h.write("src/app.py", "def run(x):\n    return x or 0\n")
    assert run_gate_on(h) == []
    hide_with_clean_filter(h)
    assert_blocked_without_engine(h, FILTERS_CHANGED)


HIDDEN = "def run(x):\n    return 'hidden'\n"


def stage_hidden_edit_and_remove_the_filter(h):
    """The attack the pin cannot see: the filter is gone by the stop, and the index says the edit is clean."""
    hide_with_clean_filter(h)
    h.write("src/app.py", HIDDEN)
    # Older than the index, so git trusts the stat data it records instead of rereading a racy file.
    os.utime(h.root / "src/app.py", (1_000_000_000, 1_000_000_000))
    h.run_git("add", "-A")
    h.run_git("config", "--unset", "filter.hide.clean")
    (h.root / ".git/info/attributes").unlink()
    # `git add -A` also staged .review-loop/; the edit is what must not show.
    assert "src/app.py" not in h.run_git("status", "--porcelain"), "the premise: git sees nothing"
    assert "src/app.py" not in h.run_git("diff", "--name-only", "HEAD"), (
        "the premise: git sees nothing"
    )


def test_a_staged_edit_hidden_by_a_filter_removed_before_the_stop_reaches_the_judges(h, tmp_path):
    seen, prompt = tmp_path / "seen.py", tmp_path / "prompt.txt"
    judge = tmp_path / "judge.sh"
    judge.write_text(
        f"cat > {prompt}\ncp src/app.py {seen}\nprintf 'BLOCKING: 0\\nVERDICT: PASS\\n'\n"
    )
    h.write_config(f'[reviewer]\ncommand = ["sh", "{judge}"]\n[review]\njudges = ["correctness"]\n')
    h.pin()
    stage_hidden_edit_and_remove_the_filter(h)
    assert "src/app.py" in gitwork.list_changed_files(h.root, load_existing_task(h.root)["base"])
    assert h.review().kind == loop.PASS
    assert seen.read_text() == HIDDEN, (
        "the judge must see the bytes on disk, not the committed file"
    )
    assert "- src/app.py\n" in prompt.read_text()


def test_a_pass_is_not_reused_after_a_filter_hid_a_staged_edit_and_was_removed(h):
    pass_a_review_of_other_work(h)
    stage_hidden_edit_and_remove_the_filter(h)
    assert_reviewed_with(h, h.review(), "src/app.py")


def test_a_staged_edit_hidden_by_a_removed_filter_is_work_without_a_task(h):
    """Without a task the stop is allowed but announced, not passed silently as no work."""
    stage_hidden_edit_and_remove_the_filter(h)
    assert gitwork.has_work_changes(h.root)


def test_an_untouched_file_under_a_converting_filter_is_not_a_raw_change(h):
    """Its stored form differs from its bytes on disk, as an LFS pointer does, yet nothing changed."""
    set_up_converting_filter(h)
    assert gitwork.list_raw_changes(h.root, "HEAD") == []
    h.write("src/app.py", HIDDEN)
    assert gitwork.list_raw_changes(h.root, "HEAD") == ["src/app.py"]


def test_a_review_leaves_the_user_index_byte_for_byte_unchanged(h):
    """The raw comparison hashes every file in a throwaway index, never refreshing the user's."""
    h.pin()
    stage_hidden_edit_and_remove_the_filter(h)
    # Same content, new timestamp: a refresh of the user's index would rewrite this entry.
    os.utime(h.root / TESTS, (2_000_000_000, 2_000_000_000))
    index = h.root / ".git/index"
    before = index.read_bytes()
    h.reply_all("VERDICT: PASS\n")
    assert h.review().kind == loop.PASS
    assert index.read_bytes() == before


DIFF_PRINTERS = {
    "external diff": ("diff.external", "true"),
    "textconv": ("diff.same.textconv", "true"),
}


@pytest.mark.parametrize("key, value", DIFF_PRINTERS.values(), ids=DIFF_PRINTERS.keys())
def test_a_diff_printer_in_the_repo_config_cannot_freeze_the_fingerprint(h, key, value):
    """Each replaces the patch the fingerprint hashes; empty both times, a later edit would read as none."""
    h.write(".git/info/attributes", "src/app.py diff=same\n")
    h.run_git("config", key, value)
    h.pin()
    h.write("src/app.py", "def run(x):\n    return x or 0\n")
    h.reply_all("VERDICT: PASS\n")
    assert h.review().kind == loop.PASS
    h.write("src/app.py", "def run(x):\n    return 'later'\n")
    assert h.review().reason != "unchanged since the last passing review"


def test_an_ignored_conftest_blocks_and_names_the_file(h):
    h.write_config(
        f'[gate]\nchecks = ["{sys.executable} -m pytest -q -p no:cacheprovider tests"]\n'
    )
    h.pin()
    h.write("src/app.py", "def run(x):\n    return None\n")
    assert_blocked_without_engine(h, "check failed")
    h.write(".git/info/exclude", "conftest.py\n")
    # Loaded by pytest before the tests, it swaps the broken code for a working one: the check passes.
    h.write("conftest.py", "import src.app\n\nsrc.app.run = lambda x: x\n")
    outcome = assert_blocked_without_engine(h, "ignored files that test tooling loads")
    assert [f.title for f in outcome.findings] == ["ignored files that test tooling loads"]
    assert outcome.findings[0].evidence.startswith("conftest.py: ignored by git")


@pytest.mark.parametrize("name", ["sitecustomize.py", "tests/pytest.ini", "evil.pth"])
def test_other_ignored_files_tooling_loads_block(h, name):
    h.pin()
    h.write(".git/info/exclude", f"/{name}\n")
    h.write(name, "")
    assert any(name in f.evidence for f in run_gate_on(h))


def test_an_ignored_virtualenv_with_conftest_files_inside_does_not_block(h):
    h.write(".gitignore", ".venv/\n*.log\n")
    h.commit("ignore")
    h.pin()
    h.write(".venv/lib/python3.11/site-packages/x/conftest.py", "")
    h.write(".venv/lib/python3.11/site-packages/x.pth", "")
    h.write("run.log", "noise\n")
    assert gitwork.list_ignored_autoloaded(h.root) == []
    assert run_gate_on(h) == []


def test_a_pass_is_not_reused_after_an_ignored_conftest_appears(h):
    pass_a_review_of_other_work(h)
    h.write(".git/info/exclude", "conftest.py\n")
    h.write("conftest.py", "")
    outcome = h.review()
    assert outcome.kind == loop.BLOCK
    assert outcome.findings[0].title == "ignored files that test tooling loads"
