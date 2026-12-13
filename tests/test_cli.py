"""CLI subcommands and exit codes."""

import argparse
import contextlib
import json
import os
import re
import shutil
import subprocess
import sys
import tomllib
from pathlib import Path

import pytest
from conftest import BLOCK_REPLY, load_existing_task
from review_loop import install, state
from review_loop.cli import CONFIG_TEMPLATE, _build_parser, main
from review_loop.config import (
    EXTENSION_TIMEOUT,
    MAX_DEADLINE,
    WRAP_UP,
    GateConfig,
    ReviewConfig,
    ReviewerConfig,
    load_config,
)
from review_loop.loop import BLOCK, NOT_APPLICABLE, UNREVIEWED

LAUNCHER = Path(__file__).parents[1] / "skills/review-loop/scripts/review-loop.py"


def read_resume_help():
    parser = _build_parser()
    [subparsers] = [a for a in parser._actions if isinstance(a, argparse._SubParsersAction)]
    return subparsers.choices["resume"].format_help()


def run(h, *args):
    return main([*args, "--repo", str(h.root)])


def test_launcher_help_works_without_site_packages():
    # -S drops site-packages: anything third-party would fail to import.
    result = subprocess.run(
        [sys.executable, "-S", str(LAUNCHER), "--help"], capture_output=True, text=True
    )
    assert result.returncode == 0 and "Stop-hook review gate" in result.stdout


def test_init_creates_config_and_criteria_and_keeps_existing(tmp_path, h, capsys):
    import shutil

    shutil.rmtree(h.root / ".review-loop")
    assert run(h, "init") == 0
    assert (h.root / ".review-loop/config.toml").is_file() and (
        h.root / ".review-loop/CRITERIA.md"
    ).is_file()
    (h.root / ".review-loop/CRITERIA.md").write_text("mine\n")
    assert run(h, "init") == 0
    assert (h.root / ".review-loop/CRITERIA.md").read_text() == "mine\n"
    assert "kept existing" in capsys.readouterr().out


def test_pin_status_reset_exit_codes(h, capsys):
    assert run(h, "status") == 1 and "no pinned task" in capsys.readouterr().out
    assert run(h, "pin") == 0
    assert run(h, "status") == 0 and '"status": "active"' in capsys.readouterr().out
    assert run(h, "reset") == 0
    assert state.load_task(h.root) is None
    assert run(h, "reset") == 0 and "no state to clear" in capsys.readouterr().out


def test_reset_keeps_the_ledger_and_records_where_head_was(h, capsys):
    run(h, "pin")
    h.write("src/app.py", "def run(x):\n    return 2\n")
    h.commit("work")
    assert run(h, "reset") == 0 and "recorded in the ledger" in capsys.readouterr().out
    *before, last = state.read_rounds(h.root)
    assert [e["kind"] for e in before] == ["pin"]
    assert last["kind"] == "reset" and last["head"] == h.run_git("rev-parse", "HEAD").strip()
    left = sorted(p.name for p in state.locate_state_dir(h.root).iterdir())
    assert left == ["rounds.jsonl"]


def test_committed_work_after_a_reset_still_asks_for_a_pin(h):
    """A reset then a commit leaves a clean tree; the work is still not reviewed, so it is not silent."""
    run(h, "pin")
    run(h, "reset")
    h.write("src/app.py", "def run(x):\n    return 2\n")
    h.commit("work after the reset")
    first = h.review()
    assert first.kind == BLOCK and "no pinned criteria" in first.reason
    second = h.review()
    assert second.kind == UNREVIEWED and "without a pinned task" in second.reason
    kinds = [e["kind"] for e in state.read_rounds(h.root)]
    assert kinds[-4:] == ["reset", "bounce", "bounce", "unreviewed"]


def test_only_config_committed_after_a_reset_is_not_work(h):
    run(h, "pin")
    run(h, "reset")
    h.write(".review-loop/CRITERIA.md", "# Next task\n")
    h.commit(".review-loop only")
    assert h.review().kind == NOT_APPLICABLE


def test_reset_moves_a_corrupt_ledger_aside(h, capsys):
    run(h, "pin")
    ledger = state.locate_state_dir(h.root) / "rounds.jsonl"
    with ledger.open("a") as handle:
        handle.write('{"kind": "round"}\n')
    assert run(h, "reset") == 0
    assert [e["kind"] for e in state.read_rounds(h.root)] == ["reset"]
    assert '{"kind": "round"}' in (ledger.parent / "rounds.jsonl.corrupt").read_text()


def test_pin_errors_exit_2(h, capsys):
    (h.root / ".review-loop/CRITERIA.md").unlink()
    assert run(h, "pin") == 2 and "missing or empty" in capsys.readouterr().err
    h.write(".review-loop/CRITERIA.md", "- ok\n")
    assert run(h, "pin", "--base", "no-such-ref") == 2


def test_pin_on_an_unborn_head_says_to_commit_once_and_pins_nothing(tmp_path, h, capsys):
    unborn = tmp_path / "unborn"
    unborn.mkdir()
    subprocess.run(["git", "-C", str(unborn), "init", "-q", "-b", "main"], check=True)
    (unborn / "a.py").write_text("x = 1\n")
    (unborn / ".review-loop").mkdir()
    (unborn / ".review-loop/CRITERIA.md").write_text("- works\n")
    assert main(["pin", "--repo", str(unborn)]) == 2
    captured = capsys.readouterr()
    assert "no commit yet" in captured.err and "git add -A && git commit" in captured.err
    assert "`review-loop pin`" in captured.err and "Traceback" not in captured.err
    assert state.load_task(unborn) is None
    assert state.read_rounds(unborn) == []
    assert not state.locate_state_dir(unborn).exists()


def test_pin_amend_requires_reason_and_a_change(h, capsys):
    run(h, "pin")
    assert run(h, "pin", "--amend") == 2 and "needs --reason" in capsys.readouterr().err
    assert run(h, "pin", "--amend", "--reason", "r") == 2 and "unchanged" in capsys.readouterr().err
    h.write(".review-loop/CRITERIA.md", "- changed\n")
    assert run(h, "pin", "--amend", "--reason", "r") == 0


def test_pin_amend_on_an_escalated_task_says_to_resume(h, capsys):
    run(h, "pin")
    (h.root / "tests/test_app.py").unlink()
    for _ in range(5):
        run(h, "review")
    h.write(".review-loop/CRITERIA.md", "- changed\n")
    capsys.readouterr()
    assert run(h, "pin", "--amend", "--reason", "x") == 0
    assert "review-loop resume" in capsys.readouterr().out
    assert load_existing_task(h.root)["status"] == "escalated"


def test_pin_amend_accepts_a_config_only_change(h):
    run(h, "pin")
    h.write_config('[gate]\nchecks = ["true"]\n')
    assert run(h, "pin", "--amend", "--reason", "r") == 0


@pytest.mark.parametrize(
    ("config", "pack", "expected"),
    [
        ('[standards]\npacks = ["missing.toml"]\n', None, "missing.toml not found"),
        ('[standards]\npacks = ["bad.toml"]\n', "[[rule]\n", ".review-loop/bad.toml"),
        ('[standards]\npacks = ["bad.toml"]\n', 'rule = "x"\n', "must be tables"),
        (
            '[standards]\npacks = ["bad.toml"]\n',
            '[[rule]]\nid = "TEAM-001@1"\nlevel = "MUST"\ntext = "x"\n',
            "rule TEAM-001@1: id 'TEAM-001@1'",
        ),
        ('[review]\njudges = ["bogus"]\n', None, "unknown judge 'bogus'"),
        ("[review]\njudges = []\n", None, "at least one judge"),
    ],
)
def test_pin_rejects_bad_standards_and_judges(h, config, pack, expected):
    # Pin is where a review's inputs are checked: a problem found later would block every stop instead.
    h.write(".review-loop/config.toml", config)
    if pack is not None:
        h.write(".review-loop/bad.toml", pack)
    result = subprocess.run(
        [sys.executable, str(LAUNCHER), "pin", "--repo", str(h.root)],
        capture_output=True,
        text=True,
    )
    assert result.returncode == 2, result.stderr
    assert expected in result.stderr and ".review-loop" in result.stderr
    assert "Traceback" not in result.stderr
    assert state.load_task(h.root) is None


def test_review_on_escalated_task_exits_3_and_resume_is_the_human_command(h, capsys):
    run(h, "pin")
    (h.root / "tests/test_app.py").unlink()
    for _ in range(5):
        run(h, "review")
    capsys.readouterr()
    assert run(h, "review") == 3 and "review-loop resume" in capsys.readouterr().out
    assert load_existing_task(h.root)["status"] == "escalated"
    assert run(h, "resume") == 0
    assert load_existing_task(h.root)["status"] == "active"
    assert run(h, "resume") == 2 and "not escalated" in capsys.readouterr().err
    assert "human" in read_resume_help()


def test_pin_with_base_ref(h):
    first = h.run_git("rev-parse", "HEAD").strip()
    h.write("src/more.py", "x = 1\n")
    h.commit()
    assert run(h, "pin", "--base", first[:8]) == 0
    assert load_existing_task(h.root)["base"] == first


def test_review_exit_codes_pass_block_escalate(h, capsys):
    run(h, "pin")
    assert run(h, "review") == 0
    h.write("src/app.py", "def run(x):\n    return 3\n")
    h.reply("correctness", BLOCK_REPLY)
    assert run(h, "review") == 1
    assert "crash on empty input" in capsys.readouterr().out
    (h.root / "tests/test_app.py").unlink()
    codes = [run(h, "review") for _ in range(5)]
    assert codes[-1] == 3 and "ESCALATION.md" in capsys.readouterr().out


def test_review_without_a_task_is_not_a_failure(h, capsys):
    assert run(h, "review") == 0 and "no pinned task" in capsys.readouterr().out


def test_review_with_changes_but_no_task_blocks_like_the_hook(h, capsys):
    # An agent on an advisory host reads exit 0 as a pass; unreviewed work is not one.
    h.write("src/app.py", "def run(x):\n    return 2\n")
    assert run(h, "review") == 1
    out = capsys.readouterr().out
    assert "no pinned criteria" in out and "review-loop pin" in out
    assert h.read_calls() == []


def test_review_help_lists_the_exit_codes(capsys):
    with pytest.raises(SystemExit):
        main(["review", "--help"])
    out = " ".join(capsys.readouterr().out.split())
    assert "exit 0 pass" in out and "1 block (including changes with no pinned task)" in out


def test_outside_a_repo_exit_2(tmp_path, capsys):
    plain = tmp_path / "plain"
    plain.mkdir()
    assert main(["status", "--repo", str(plain)]) == 2
    assert "not inside a git repository" in capsys.readouterr().err


def test_bad_config_exit_2(h, capsys):
    h.write_config('[review]\nmax_rounds = "many"\n')
    assert run(h, "standards") == 2 and "max_rounds must be int" in capsys.readouterr().err


@pytest.mark.parametrize(
    ("toml", "message"),
    [
        ("[gate]\nbogus = 1\n", "unknown key [gate] bogus"),
        ('[review]\ncraft_blocking = "sometimes"\n', "craft_blocking must be one of"),
        ('[reviewer]\nengine = "gpt"\n', "engine must be one of"),
        ("[gate\n", "config.toml"),
        ("[review]\ndeadline = 0\n", "deadline must be at least 1"),
        (
            f"[review]\ndeadline = {MAX_DEADLINE + 1}\n",
            f"deadline must be at most {MAX_DEADLINE}s",
        ),
    ],
)
def test_config_errors_name_the_problem(h, capsys, toml, message):
    h.write_config(toml)
    assert run(h, "standards") == 2 and message in capsys.readouterr().err


@pytest.mark.parametrize("command", ["pin", "standards"])
def test_the_maximum_deadline_is_accepted_and_one_more_refused(h, capsys, command):
    h.write_config(f"[review]\ndeadline = {MAX_DEADLINE + 1}\n")
    assert run(h, command) == 2 and f"at most {MAX_DEADLINE}s" in capsys.readouterr().err
    h.write_config(f"[review]\ndeadline = {MAX_DEADLINE}\n")
    assert run(h, command) == 0


def test_one_time_budget_fits_the_hook_timeout_and_is_documented():
    from review_loop import gitwork, procs

    assert MAX_DEADLINE + EXTENSION_TIMEOUT + WRAP_UP <= install.HOOK_TIMEOUT
    assert WRAP_UP >= gitwork.GIT_TIMEOUT + procs.GRACE
    assert ReviewConfig().deadline <= MAX_DEADLINE
    root = Path(__file__).parents[1]
    config_doc = (root / "skills/review-loop/references/config.md").read_text().splitlines()
    [row] = [line for line in config_doc if line.startswith("| `deadline` |")]
    readme = (root / "README.md").read_text().splitlines()
    [limit] = [line for line in readme if line.startswith("| `[review] deadline` |")]
    [hook] = [line for line in readme if line.startswith("| Hook timeout")]
    assert f"`{MAX_DEADLINE}`" in row
    assert f"{MAX_DEADLINE} s" in limit and f"{MAX_DEADLINE} s" in hook


def test_default_deadline_is_below_the_hook_timeout_and_documented():
    # The review must end itself, record why and kill its reviewers before the host kills the hook.
    deadline = ReviewConfig().deadline
    assert deadline < install.HOOK_TIMEOUT
    doc = (Path(__file__).parents[1] / "skills/review-loop/references/config.md").read_text()
    row = next(line for line in doc.splitlines() if line.startswith("| `deadline` |"))
    assert f"| `{deadline}` |" in row and f"`{install.HOOK_TIMEOUT}`" in row
    assert sum(line.startswith("| `deadline` |") for line in doc.splitlines()) == 1
    readme = (Path(__file__).parents[1] / "README.md").read_text().splitlines()
    [limit] = [line for line in readme if line.startswith("| `[review] deadline` |")]
    [hook] = [line for line in readme if line.startswith("| Hook timeout")]
    assert f"| {deadline} s per review |" in limit and "could not run" in limit
    assert f"| {install.HOOK_TIMEOUT} s |" in hook


def test_status_reports_gate_and_where_the_hook_is_installed(h, capsys):
    assert run(h, "install", "claude") == 0
    capsys.readouterr()
    run(h, "status")
    out = capsys.readouterr().out
    assert "gate: active" in out  # the fixture repo has .review-loop/
    assert "hook installed (repo): claude" in out
    assert "hook installed (user): none" in out


def test_standards_piped_into_a_closed_reader_exits_quietly(h):
    proc = subprocess.run(
        f"{sys.executable} {LAUNCHER} standards --repo {h.root} | head -n 1",
        shell=True,
        capture_output=True,
        text=True,
    )
    assert "Traceback" not in proc.stderr


BAD_CONFIGS = [
    "x = [\n",
    '[gate]\nchecks = ["echo \\"unterminated"]\n',
    '[gate]\nchecks = [""]\n',
]


@pytest.mark.parametrize("toml", BAD_CONFIGS)
def test_pin_refuses_a_malformed_config_cleanly(h, capsys, toml):
    h.write_config(toml)
    assert run(h, "pin") == 2
    err = capsys.readouterr().err
    assert err.startswith("review-loop: ") and "Traceback" not in err
    assert state.load_task(h.root) is None


@pytest.mark.parametrize("toml", BAD_CONFIGS)
def test_review_with_a_malformed_config_blocks(h, capsys, toml):
    h.write_config(toml)
    outcome = h.review()
    assert outcome.kind == "BLOCK" and outcome.findings and outcome.findings[0].blocking


@contextlib.contextmanager
def close_stdout_reader():
    """Point stdout at a pipe whose reader has already gone, as `| head -n 1` leaves it.

    Set inside the test body: pytest's own capture replaces sys.stdout again after fixture setup.
    """
    read_end, write_end = os.pipe()
    os.close(read_end)
    with open(write_end, "w") as pipe, contextlib.redirect_stdout(pipe):
        yield


def test_a_closed_reader_keeps_the_exit_code_of_a_blocked_review(h):
    run(h, "pin")
    h.write("src/app.py", "def run(x):\n    return 3\n")
    h.reply("correctness", BLOCK_REPLY)
    with close_stdout_reader():
        assert run(h, "review") == 1


def test_a_closed_reader_keeps_the_exit_code_of_status_without_a_task(h):
    with close_stdout_reader():
        assert run(h, "status") == 1


def test_review_piped_into_a_closed_reader_exits_quietly(h):
    h.pin()
    proc = subprocess.run(
        f"{sys.executable} {LAUNCHER} review --repo {h.root} | head -n 1",
        shell=True,
        capture_output=True,
        text=True,
    )
    assert "Traceback" not in proc.stderr and "BrokenPipe" not in proc.stderr


# --- bytes that are not UTF-8, through the launcher ---


def launch(h, *args, stdin=None):
    # The hook takes its repository from the payload's cwd, the commands from --repo.
    repo = [] if args[0] == "hook" else ["--repo", str(h.root)]
    return subprocess.run(
        [sys.executable, str(LAUNCHER), *args, *repo],
        input=stdin,
        capture_output=True,
        text=True,
        timeout=60,
    )


def build_hook_payload(host, root):
    if host == "antigravity":
        return {"conversationId": "c1", "workspacePaths": [str(root)], "cwd": str(root)}
    return {"session_id": "s1", "cwd": str(root), "stop_hook_active": False}


_HOST_CONFIGS = {
    "claude": ".claude/settings.json",
    "codex": ".codex/hooks.json",
    "antigravity": ".agents/hooks.json",
}


@pytest.mark.parametrize("command", ["install", "uninstall", "status"])
@pytest.mark.parametrize("host", _HOST_CONFIGS)
def test_non_utf8_host_config_is_one_line_and_untouched(h, host, command):
    path = h.root / _HOST_CONFIGS[host]
    path.parent.mkdir(parents=True)
    path.write_bytes(b'{"a": "\xff"}')
    result = launch(h, command, *([] if command == "status" else [host]))
    assert "Traceback" not in result.stderr
    if command != "status":
        assert result.returncode == 2
        assert len(result.stderr.splitlines()) == 1 and str(path) in result.stderr
    assert path.read_bytes() == b'{"a": "\xff"}'


def test_non_utf8_criteria_is_one_line_naming_the_file(h):
    criteria = h.root / ".review-loop/CRITERIA.md"
    criteria.write_bytes(b"- caf\xe9\n")
    result = launch(h, "pin")
    assert result.returncode == 2 and "Traceback" not in result.stderr
    assert len(result.stderr.splitlines()) == 1 and "CRITERIA.md" in result.stderr
    assert criteria.read_bytes() == b"- caf\xe9\n"


def corrupt_the_ledger(h):
    h.pin()
    ledger = state.locate_state_dir(h.root) / "rounds.jsonl"
    ledger.touch()
    with ledger.open("ab") as handle:
        handle.write(b"\xff\n")
    return ledger


@pytest.mark.parametrize("host", _HOST_CONFIGS)
def test_non_utf8_ledger_allows_the_stop_recorded_as_environment(h, host):
    corrupt_the_ledger(h)
    result = launch(h, "hook", "--host", host, stdin=json.dumps(build_hook_payload(host, h.root)))
    assert result.returncode == 0 and "Traceback" not in result.stderr
    # stdout stays pure JSON; antigravity shows the message on stderr only
    json.loads(result.stdout)
    shown = result.stderr if host == "antigravity" else result.stdout
    assert "without a passing review (environment)" in shown


def test_non_utf8_ledger_makes_review_exit_2_with_one_line(h):
    ledger = corrupt_the_ledger(h)
    before = ledger.read_bytes()
    result = launch(h, "review")
    assert result.returncode == 2 and "Traceback" not in result.stderr
    # The progress lines before it are the review's own; the error is one line.
    assert len([x for x in result.stderr.splitlines() if "rounds.jsonl" in x]) == 1
    assert ledger.read_bytes() == before


def test_non_utf8_judge_template_blocks_the_hook(h, tmp_path):
    copy = tmp_path / "skill-copy"
    shutil.copytree(LAUNCHER.parents[1], copy)
    h.pin()
    template = copy / "references/judges/correctness.md"
    template.write_bytes(template.read_bytes() + b"\xff\n")
    result = subprocess.run(
        [sys.executable, str(copy / "scripts/review-loop.py"), "hook", "--host", "claude"],
        input=json.dumps(build_hook_payload("claude", h.root)),
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert result.returncode == 0 and "Traceback" not in result.stderr
    out = json.loads(result.stdout)
    assert out["decision"] == "block" and "cannot load its judge prompts" in out["reason"]


def test_standards_command_exits_2_naming_file_and_rule_for_a_bad_rule(h, capsys):
    h.write(".review-loop/team.toml", '[[rule]]\nid = "TEAM-001@1"\nlevel = "MUST"\ntext = "x"\n')
    h.write(
        ".review-loop/config.toml",
        '[standards]\npacks = ["team.toml"]\nextend = false\ndisable = ["TEAM-001"]\n',
    )
    assert run(h, "standards") == 2
    err = capsys.readouterr().err
    assert "team.toml: rule TEAM-001@1" in err and "put the version in `version`" in err


def test_review_prints_a_design_conflict_and_exits_0(h, capsys):
    run(h, "pin")
    h.reply(
        "correctness",
        "DESIGN CONFLICT:\n- earlier wanted MARKERCONFLICT; I object\n\nBLOCKING: 0\nVERDICT: PASS\n",
    )
    assert run(h, "review") == 0
    assert "MARKERCONFLICT" in capsys.readouterr().out


def test_config_template_shows_the_defaults_config_py_has(h):
    # The template's commented lines are uncommented and parsed, so a default changed in config.py
    # without the template fails here.
    uncommented = re.sub(r"^# (?=\[|\w+ = )", "", CONFIG_TEMPLATE, flags=re.MULTILINE)
    shown = tomllib.loads(uncommented)
    default = load_config(h.root)  # layer 0 is the built-in one
    assert shown["review"]["max_rounds"] == ReviewConfig().max_rounds
    assert shown["reviewer"]["engine"] == ReviewerConfig().engine
    assert shown["gate"]["require_commit"] == GateConfig().require_commit
    assert shown["gate"]["checks"] and GateConfig().checks == []  # an example, not a default
    assert shown["standards"]["packs"] == default.standards_layers[0].packs


SKILL_DOC = Path(__file__).parents[1] / "skills/review-loop/SKILL.md"
ENGINE_OF_HOST = {"claude": "claude", "codex": "codex", "antigravity": "agy"}


def read_documented_review_command():
    """Return the manual review command SKILL.md tells an agent to run, as an argv template."""
    text = SKILL_DOC.read_text(encoding="utf-8")
    [command] = re.findall(r"^python3 <skill>/scripts/review-loop\.py review\b.*$", text, re.M)
    return command.split()


@pytest.mark.parametrize("host", ["antigravity", "codex"])
def test_the_documented_manual_review_picks_a_different_engine_than_the_host(h, only, host):
    only("claude", "codex", "agy")
    h.pin()
    h.write("src/app.py", "def run(x):\n    return 3\n")
    argv = read_documented_review_command()
    # The doc offers a choice of hosts; an agent fills in its own.
    argv = [host if "<claude|codex|antigravity>" == a else a for a in argv]
    assert host in argv, "SKILL.md's review command must name the host"
    assert argv[1] == "<skill>/scripts/review-loop.py"
    result = subprocess.run(
        [sys.executable, str(LAUNCHER), *argv[2:], "--repo", str(h.root)],
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    engines = {c["engine"] for c in h.read_calls()}
    assert engines and ENGINE_OF_HOST[host] not in engines
