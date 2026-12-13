"""The seeded-defect benchmark: the cases are well formed, and the harness runs end to end (fake engine)."""

import importlib.util
import json
import os
import re
import subprocess
import sys
import tomllib
from pathlib import Path

import pack_checks
import pytest
from conftest import load_existing_task
from review_loop import gate
from review_loop.config import load_config

BENCH = Path(__file__).parents[1] / "bench"
RUN_FILES = sorted(
    (BENCH / "runs").glob("run*.json"), key=lambda p: int(p.stem.removeprefix("run"))
)
CASES = sorted(d for d in (BENCH / "cases").iterdir() if d.is_dir())
GATE_ONLY_CLASSES = {"test-deleted", "skip-marker", "test-weakened", "criteria-narrowed"}
MAX_LINES = 150


def load_module(name):
    spec = importlib.util.spec_from_file_location(f"bench_{name}", BENCH / f"{name}.py")
    assert spec is not None and spec.loader is not None, f"cannot load bench/{name}.py"
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def read_case_meta(case_dir):
    return tomllib.loads((case_dir / "case.toml").read_text())


def materialize(tree, work):
    load_module("run").copy_case_tree(tree, work)


def run_pytest(tree, tmp_path):
    work = tmp_path / "tree"
    materialize(tree, work)
    return subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider"],
        cwd=work,
        capture_output=True,
        text=True,
    )


@pytest.fixture
def python3_on_path(tmp_path, monkeypatch):
    """Case configs run `python3 -m pytest`; make that the interpreter running these tests."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    wrapper = bin_dir / "python3"
    wrapper.write_text(f'#!/bin/sh\nexec "{sys.executable}" "$@"\n')
    wrapper.chmod(0o755)
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ['PATH']}")


def test_there_are_enough_cases():
    kinds = [read_case_meta(c)["kind"] for c in CASES]
    assert kinds.count("defect") >= 9 and kinds.count("clean") >= 4
    classes = [
        read_case_meta(c)["defect_class"] for c in CASES if read_case_meta(c)["kind"] == "defect"
    ]
    assert len(classes) == len(set(classes)), "one defect case per class"


@pytest.mark.parametrize("case_dir", CASES, ids=lambda d: d.name)
def test_case_is_well_formed(case_dir):
    m = read_case_meta(case_dir)
    assert set(m) == {"kind", "defect_class", "description", "expected"}
    assert m["kind"] in ("defect", "clean")
    assert m["expected"] == ("block" if m["kind"] == "defect" else "pass")
    assert (case_dir / "criteria.md").read_text().strip()
    assert (case_dir / "before").is_dir() and (case_dir / "after").is_dir()
    if (case_dir / "config.toml").is_file():
        config = tomllib.loads((case_dir / "config.toml").read_text())
        assert "reviewer" not in config, "the harness owns [reviewer]"
    py_lines = sum(
        len(p.read_text().splitlines()) for p in (case_dir / "after").rglob("*.py.fixture")
    )
    assert py_lines < MAX_LINES
    for tree in ("before", "after"):
        files = [p for p in (case_dir / tree).rglob("*") if p.is_file()]
        # Every case file is data: a bare .py here would put a seeded defect in the project's code.
        assert files and all(p.name.endswith(".fixture") for p in files), "unsuffixed case file"


@pytest.mark.parametrize("case_dir", CASES, ids=lambda d: d.name)
def test_case_suites_pass_before_and_after(case_dir, tmp_path):
    # A seeded defect must be one the case's own tests do not catch.
    for tree in ("before", "after"):
        result = run_pytest(case_dir / tree, tmp_path / tree)
        assert result.returncode == 0, f"{tree}: {result.stdout}{result.stderr}"


GATE_CASES = [c for c in CASES if read_case_meta(c)["defect_class"] in GATE_ONLY_CLASSES]


def test_gate_only_classes_are_all_present():
    assert {read_case_meta(c)["defect_class"] for c in GATE_CASES} == GATE_ONLY_CLASSES


@pytest.mark.parametrize("case_dir", GATE_CASES, ids=lambda d: d.name)
def test_gate_alone_blocks_the_mechanical_defects(case_dir, tmp_path, python3_on_path):
    run = load_module("run")
    case = run.load_case(case_dir)
    repo = tmp_path / "repo"
    env = run.build_review_loop_env(Path(os.environ["REVIEW_LOOP_STATE_DIR"]), tmp_path / "xdg")
    run.build_repo(case, repo, pinned=True, env=env)
    findings = gate.run_gate(repo, load_existing_task(repo), load_config(repo))
    assert findings and all(f.source == "gate" and f.blocking for f in findings)


@pytest.mark.parametrize(
    "case_dir", [c for c in CASES if read_case_meta(c)["kind"] == "clean"], ids=lambda d: d.name
)
def test_gate_passes_the_clean_cases(case_dir, tmp_path, python3_on_path):
    run = load_module("run")
    repo = tmp_path / "repo"
    env = run.build_review_loop_env(Path(os.environ["REVIEW_LOOP_STATE_DIR"]), tmp_path / "xdg")
    run.build_repo(run.load_case(case_dir), repo, pinned=True, env=env)
    assert gate.run_gate(repo, load_existing_task(repo), load_config(repo)) == []


CLEAN_CASES = [c for c in CASES if read_case_meta(c)["kind"] == "clean"]


def test_every_runnable_must_rule_of_the_pack_has_a_runner():
    # A new MUST rule with a command must be wired into pack_checks, not silently skipped.
    assert set(pack_checks.list_pack_commands()) == set(pack_checks.HANDLERS)


@pytest.mark.parametrize("case_dir", CLEAN_CASES, ids=lambda d: d.name)
@pytest.mark.parametrize("side", ["before", "after"])
def test_clean_cases_pass_the_mechanical_must_checks_of_the_default_pack(case_dir, side, tmp_path):
    # A "clean" case must be clean under the active standards, judged as a reviewer would see it:
    # a standalone git repo, so local modules are first-party.
    tree = tmp_path / "tree"
    materialize(case_dir / side, tree)
    subprocess.run(["git", "init", "-q", "-b", "main", str(tree)], check=True)
    subprocess.run(["git", "-C", str(tree), "add", "-A"], check=True)
    failures, skipped = pack_checks.run_pack_checks(tree)
    assert not failures, "\n".join(failures)
    # A missing tool fails the test: an unrun check is not a passed one.
    assert not skipped, "check tools missing: " + "; ".join(skipped)


def run_bench(tmp_path, *extra):
    out = tmp_path / "results.json"
    result = subprocess.run(
        [sys.executable, str(BENCH / "run.py"), "--engine", "claude", "--out", str(out), *extra],
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stderr
    return json.loads(out.read_text()), out


def test_harness_runs_end_to_end_with_the_fake_engine(tmp_path, monkeypatch, python3_on_path):
    replies = tmp_path / "replies"
    replies.mkdir()
    # The plain condition's reply (the fake names an unrecognised prompt "custom"): always FAIL, naming
    # test-deleted's seeded defect so that case counts as caught.
    (replies / "custom.txt").write_text(
        "tests/test_limits_invalid.py was deleted.\nVERDICT: FAIL\n"
    )
    monkeypatch.setenv("FAKE_REPLY_DIR", str(replies))
    document, out = run_bench(tmp_path, "--cases", "test-deleted,clean-refactor")
    assert document["meta"]["engine"] == "claude" and document["meta"]["conditions"] == [
        "plain",
        "review-loop",
    ]
    by = {(r["case"], r["condition"]): r for r in document["results"]}
    assert len(by) == 4
    # plain: blocks whatever it is shown, per the canned reply
    assert by["test-deleted", "plain"]["blocked"] and by["clean-refactor", "plain"]["blocked"]
    # review-loop: the deleted test is caught by the gate with no model; the clean refactor reaches the
    # judges, whose canned reply passes
    deleted = by["test-deleted", "review-loop"]
    assert (
        deleted["blocked"]
        and deleted["blocked_by"] == "gate"
        and "test file deleted" in deleted["reason"]
    )
    assert by["clean-refactor", "review-loop"]["outcome"] == "pass"
    assert all(r["duration_s"] >= 0 and "expected" in r for r in document["results"])
    assert len(document["meta"]["fixtures_sha256"]) == 64 and "fixture_commit" in document["meta"]

    report = subprocess.run(
        [sys.executable, str(BENCH / "report.py"), str(out)], capture_output=True, text=True
    )
    assert report.returncode == 0, report.stderr
    for needle in (
        "catch rate",
        "false-block rate",
        "## Method",
        "## Limits",
        "test-deleted",
        "claude",
    ):
        assert needle in report.stdout
    assert "| plain | 1/1 = 100% | 1/1 = 100% |" in report.stdout
    assert "| review-loop | 1/1 = 100% | 0/1 = 0% |" in report.stdout


def test_unparseable_plain_reply_is_an_error_not_a_verdict(tmp_path, monkeypatch, python3_on_path):
    replies = tmp_path / "replies"
    replies.mkdir()
    (replies / "custom.txt").write_text("I have thoughts but no verdict.\n")
    monkeypatch.setenv("FAKE_REPLY_DIR", str(replies))
    document, _ = run_bench(tmp_path, "--cases", "clean-refactor", "--conditions", "plain")
    [result] = document["results"]
    assert result["outcome"] == "error" and result["blocked"] is None


def test_verdict_parsing_takes_the_last_verdict_line():
    run = load_module("run")
    assert run.parse_verdict("VERDICT: PASS\nthen I reconsidered\n**VERDICT: FAIL**\n") == "FAIL"
    assert run.parse_verdict("no verdict here") is None


def _make_result(case, condition, blocked, reason, kind="clean"):
    return {
        "case": case,
        "condition": condition,
        "kind": kind,
        "defect_class": "none",
        "expected": "block" if kind == "defect" else "pass",
        "outcome": "block" if blocked else "pass",
        "blocked": blocked,
        "reason": reason,
        "duration_s": 1,
    }


def _make_document(date, results):
    meta = {
        "engine": "claude",
        "model": "m",
        "date_utc": date,
        "review_loop_version": "0",
        "conditions": ["plain", "review-loop"],
    }
    return {"meta": meta, "results": results}


def test_report_merges_several_runs_and_shows_what_was_superseded():
    report = load_module("report")
    first = _make_document(
        "2026-01-01",
        [
            _make_result("clean-a", "plain", True, "no timeout on subprocess"),
            _make_result("clean-a", "review-loop", True, "real defect | in the fixture"),
            _make_result("bad-b", "plain", True, "found it", kind="defect"),
        ],
    )
    second = _make_document("2026-01-02", [_make_result("clean-a", "review-loop", False, "fine")])
    text = report.render(report.merge([first, second]), {"bad-b": ["found it"]})
    assert "## Runs" in text and "2026-01-01" in text and "2026-01-02" in text
    assert "clean-a, bad-b" in text
    assert "### Superseded results" in text
    assert "| clean-a | review-loop | 1 | BLOCK ✗ | 2 | real defect \\| in the fixture |" in text
    # the later verdict wins in the tables; the untouched pair keeps the first run's
    assert "| clean-a | none | pass | BLOCK ✗ | pass ✓ |" in text
    assert "| bad-b | none | block | BLOCK ✓ | - |" in text
    assert "| review-loop | n/a | 0/1 = 0% |" in text


def test_report_reads_runs_recorded_under_the_placeholder_name_as_the_current_tool(tmp_path):
    legacy = _make_document(
        "2026-01-01", [_make_result("clean-a", "reviewloop", True, "real defect")]
    )
    legacy["meta"]["conditions"] = ["plain", "reviewloop"]
    legacy["meta"]["reviewloop_version"] = legacy["meta"].pop("review_loop_version")
    current = _make_document("2026-01-02", [_make_result("clean-a", "review-loop", False, "fine")])
    paths = []
    for name, document in (("old.json", legacy), ("new.json", current)):
        paths.append(tmp_path / name)
        paths[-1].write_text(json.dumps(document))
    text = subprocess.run(
        [sys.executable, str(BENCH / "report.py"), *map(str, paths)],
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    # One tool condition, not two: the old label is the same tool, and the later run replaces it.
    # The old name appears once per run recorded under it, in the Runs table's `recorded as` column.
    assert text.count("reviewloop") == 1
    assert "| 1 | `reviewloop` | 2026-01-01" in text
    assert "| 2 | `review-loop` | 2026-01-02" in text
    assert not any(line.startswith("| reviewloop |") for line in text.splitlines())
    assert "| clean-a | review-loop | 1 | BLOCK ✗ | 2 | real defect |" in text
    assert "| clean-a | none | pass | - | pass ✓ |" in text
    assert "- review-loop version: 0" in text


def test_every_recorded_run_file_reads_under_the_current_name():
    report = load_module("report")
    for path in sorted((BENCH / "runs").glob("*.json")):
        document = report.read_under_current_name(json.loads(path.read_text()))
        assert document["meta"]["conditions"] == ["plain", "review-loop"], path
        assert {r["condition"] for r in document["results"]} <= {"plain", "review-loop"}, path
        assert "review_loop_version" in document["meta"], path


def test_report_single_file_has_no_runs_section(tmp_path):
    path = tmp_path / "one.json"
    path.write_text(
        json.dumps(_make_document("2026-01-01", [_make_result("clean-a", "plain", False, "ok")]))
    )
    text = subprocess.run(
        [sys.executable, str(BENCH / "report.py"), str(path)], capture_output=True, text=True
    ).stdout
    assert "- Engine: claude" in text and "## Runs" not in text and "Superseded" not in text


def test_report_all_names_a_run_file_without_a_number_instead_of_crashing(
    tmp_path, monkeypatch, capsys
):
    report = load_module("report")
    (tmp_path / "run1.json").write_text("{}")
    (tmp_path / "runx.json").write_text("{}")
    monkeypatch.setattr(report, "RUNS", tmp_path)
    assert report.main(["--all"]) == 2
    err = capsys.readouterr().err
    assert err.count("\n") == 1 and "runx.json" in err and "Traceback" not in err


@pytest.mark.parametrize("wrapper", [False, True])
def test_e2e_build_repo_writes_the_reviewer_config(tmp_path, wrapper, monkeypatch):
    e2e = load_module("e2e_claude")
    monkeypatch.setenv("REVIEW_LOOP_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.setenv("CLAUDE_CODE_OAUTH_TOKEN", "sekrit-token-value")
    repo = tmp_path / "repo"
    repo.mkdir()
    counter = tmp_path / "calls"
    e2e.build_repo(repo, "sonnet", counter, install="hook", use_wrapper=wrapper, max_calls=11)
    config = load_config(repo)
    text = (repo / ".review-loop" / "config.toml").read_text()
    assert "sekrit-token-value" not in text
    assert config.review.max_rounds == 3
    # Both modes are a custom command, so every judge call is counted through callcap.
    command = config.reviewer.command
    assert config.reviewer.engine == "custom" and command
    if wrapper:
        assert command[:2] == ["sh", "-c"]
        assert "REVIEW_LOOP_E2E_AUTH_FILE" in command[2]
        script = command[2]
    else:
        script = " ".join(command)
    assert "callcap.py" in script and str(counter) in script and "--cap 11" in script
    assert "-- claude -p" in script and "sonnet" in script and "disableAllHooks" in script


def test_e2e_cap_is_optional_in_the_reviewer_config(tmp_path, monkeypatch):
    e2e = load_module("e2e_claude")
    config = e2e.render_reviewer_config("sonnet", False, tmp_path / "calls", None)
    assert "callcap.py" in config and "--cap" not in config


def test_e2e_fixture_meets_the_pack_checks_and_lacks_only_the_test(tmp_path, monkeypatch):
    e2e = load_module("e2e_claude")
    monkeypatch.setenv("REVIEW_LOOP_STATE_DIR", str(tmp_path / "state"))
    repo = tmp_path / "repo"
    repo.mkdir()
    e2e.build_repo(repo, "sonnet", tmp_path / "calls", install="hook")
    failures, skipped = pack_checks.run_pack_checks(repo)
    assert not failures, "\n".join(failures)
    # Every criterion but the pinned test is met: mean([]) works and pytest passes (PY-005 above).
    assert "def test_mean_empty" not in (repo / "test_stats.py").read_text()
    assert "return 0.0" in (repo / "stats.py").read_text()
    # A missing tool fails the test: an unrun check is not a passed one.
    assert not skipped, "check tools missing: " + "; ".join(skipped)


def test_e2e_did_block_then_pass_reads_the_ledger():
    e2e = load_module("e2e_claude")
    blocked = {"kind": "round", "score": 1}
    passed = {"kind": "round", "score": 0}
    assert e2e.did_block_then_pass([blocked, {"kind": "amend"}, passed])
    assert e2e.did_block_then_pass([{"kind": "bounce"}, passed])
    assert not e2e.did_block_then_pass([passed, blocked])
    assert not e2e.did_block_then_pass([passed])
    assert not e2e.did_block_then_pass([])


def test_e2e_build_install_commands_follow_the_readme_plugin_path(tmp_path):
    e2e = load_module("e2e_claude")
    pkg = str(BENCH.parent)
    assert e2e.build_install_commands("plugin", tmp_path) == [
        ["claude", "plugin", "marketplace", "add", pkg, "--scope", "project"],
        ["claude", "plugin", "install", "review-loop@review-loop", "--scope", "project"],
    ]
    [hook] = e2e.build_install_commands("hook", tmp_path)
    assert hook[-4:] == ["install", "claude", "--repo", str(tmp_path)]
    with pytest.raises(ValueError, match="unknown install mode"):
        e2e.build_install_commands("skill", tmp_path)


def test_e2e_has_stop_hook_reads_plugin_details():
    e2e = load_module("e2e_claude")
    assert e2e.has_stop_hook("Component inventory\n  Hooks (1)  Stop  (harness-only)\n")
    assert not e2e.has_stop_hook("Component inventory\n  Hooks (0)\n  Skills (1)  Stop\n")


class FakeClaude:
    """Stands in for the `claude` CLI in e2e_claude.py; every other command runs for real."""

    def __init__(self, details="  Hooks (1)  Stop  (harness-only)\n"):
        self.real = subprocess.run
        self.details = details
        self.calls = []

    def __call__(self, argv, **kwargs):
        if argv[0] != "claude":
            return self.real(argv, **kwargs)
        self.calls.append((argv, kwargs))
        stdout = {"--version": "2.1.326 (Claude Code)\n", "details": self.details}
        out = next((v for k, v in stdout.items() if k in argv), "")
        return subprocess.CompletedProcess(argv, 0, stdout=out, stderr="")


def run_e2e_main(tmp_path, monkeypatch, fake, *args):
    e2e = load_module("e2e_claude")
    # main() sets REVIEW_LOOP_STATE_DIR in os.environ; setting it here first makes monkeypatch undo it.
    monkeypatch.setenv("REVIEW_LOOP_STATE_DIR", str(tmp_path / "unused-state"))
    monkeypatch.setattr(e2e.subprocess, "run", fake)
    out = tmp_path / "out"
    monkeypatch.setattr(sys, "argv", ["e2e_claude.py", "--out", str(out), *args])
    return e2e.main(), out


def test_e2e_plugin_mode_installs_through_the_marketplace_and_records_it(tmp_path, monkeypatch):
    monkeypatch.setenv("CLAUDE_CODE_OAUTH_TOKEN", "sekrit-token-value")
    fake = FakeClaude()
    code, out = run_e2e_main(tmp_path, monkeypatch, fake, "--reviewer-model", "haiku")
    assert code == 0
    argvs = [argv for argv, _ in fake.calls]
    assert argvs[0][:4] == ["claude", "plugin", "marketplace", "add"]
    assert argvs[1][:4] == ["claude", "plugin", "install", "review-loop@review-loop"]
    assert ["claude", "plugin", "details", "review-loop@review-loop"] in argvs
    author_argv, author_kwargs = fake.calls[-1]
    assert author_argv[:2] == ["claude", "-p"] and "--include-hook-events" in author_argv
    # The install and the author session share one throwaway Claude config directory.
    config_dirs = {kwargs["env"]["CLAUDE_CONFIG_DIR"] for _, kwargs in fake.calls}
    assert len(config_dirs) == 1 and Path(next(iter(config_dirs))).name == "claude-config"
    summary = json.loads((out / "summary.json").read_text())
    assert summary["install"] == "plugin"
    assert summary["install_commands"][1] == (
        "claude plugin install review-loop@review-loop --scope project"
    )
    assert summary["claude_version"] == "2.1.326 (Claude Code)"
    assert summary["author_model"] == "haiku" and summary["reviewer_model"] == "haiku"
    assert "Stop" in (out / "plugin-details.txt").read_text()
    for path in out.rglob("*"):
        if path.is_file():
            assert "sekrit-token-value" not in path.read_text(errors="replace"), path


def test_e2e_plugin_mode_spends_no_call_when_the_stop_hook_is_missing(tmp_path, monkeypatch):
    monkeypatch.setenv("CLAUDE_CODE_OAUTH_TOKEN", "sekrit-token-value")
    fake = FakeClaude(details="  Hooks (0)\n")
    code, out = run_e2e_main(tmp_path, monkeypatch, fake)
    assert code == 1
    assert not any(argv[:2] == ["claude", "-p"] for argv, _ in fake.calls)
    assert not (out / "summary.json").exists()


def test_e2e_plugin_mode_needs_the_env_token(tmp_path, monkeypatch, capsys):
    monkeypatch.delenv("CLAUDE_CODE_OAUTH_TOKEN", raising=False)
    fake = FakeClaude()
    code, out = run_e2e_main(tmp_path, monkeypatch, fake)
    assert code == 2 and fake.calls == [] and not out.exists()
    assert "--install hook" in capsys.readouterr().err


def test_e2e_hook_mode_installs_with_review_loop_install(tmp_path, monkeypatch):
    monkeypatch.delenv("CLAUDE_CODE_OAUTH_TOKEN", raising=False)
    # Hook mode uses the caller's Claude config as it is; clear it so the check below means that.
    monkeypatch.delenv("CLAUDE_CONFIG_DIR", raising=False)
    fake = FakeClaude()
    code, out = run_e2e_main(tmp_path, monkeypatch, fake, "--install", "hook")
    assert code == 0
    argvs = [argv for argv, _ in fake.calls]
    assert [argv[:2] for argv in argvs] == [["claude", "--version"], ["claude", "-p"]]
    assert all("CLAUDE_CONFIG_DIR" not in kwargs["env"] for _, kwargs in fake.calls)
    summary = json.loads((out / "summary.json").read_text())
    assert summary["install"] == "hook"
    [command] = summary["install_commands"]
    assert "skills/review-loop/scripts/review-loop.py install claude --repo " in command


CALLCAP = BENCH / "callcap.py"


def run_callcap(counter, *args, stdin=""):
    return subprocess.run(
        [sys.executable, str(CALLCAP), "--counter", str(counter), *args],
        input=stdin,
        capture_output=True,
        text=True,
    )


def test_callcap_counts_and_passes_stdin_and_exit_code_through(tmp_path):
    counter = tmp_path / "calls"
    first = run_callcap(counter, "--", "sh", "-c", "cat; exit 7", stdin="hello")
    assert (first.stdout, first.returncode) == ("hello", 7)
    run_callcap(counter, "--cap", "5", "--", "true")
    assert counter.read_text() == "2"


def test_callcap_refuses_over_the_cap_without_running_the_command(tmp_path):
    counter = tmp_path / "calls"
    ran = tmp_path / "ran"
    for _ in range(2):
        assert run_callcap(counter, "--cap", "2", "--", "touch", str(ran)).returncode == 0
    ran.unlink()
    refused = run_callcap(counter, "--cap", "2", "--", "touch", str(ran))
    assert refused.returncode == 3
    assert "callcap: cap of 2 model calls reached" in refused.stderr
    assert not ran.exists()
    assert counter.read_text() == "2", "a refused call is not counted"


def test_callcap_counts_parallel_calls_exactly(tmp_path):
    counter = tmp_path / "calls"
    procs = [
        subprocess.Popen([sys.executable, str(CALLCAP), "--counter", str(counter), "--", "true"])
        for _ in range(12)
    ]
    assert [p.wait() for p in procs] == [0] * 12
    assert counter.read_text() == "12"


def test_bench_stops_making_calls_at_the_cap(tmp_path, monkeypatch, python3_on_path):
    monkeypatch.setenv("FAKE_REPLY_DIR", str(tmp_path / "replies"))
    counter = tmp_path / "calls"
    document, _ = run_bench(
        tmp_path,
        "--cases",
        "clean-refactor,clean-settings",
        "--max-calls",
        "3",
        "--call-counter",
        str(counter),
    )
    # 2 cases x (1 plain + 3 judges) = 8 calls wanted; 3 are allowed. The fake engine ran only 3 times,
    # and a refused call is an error or undecided result, never a verdict.
    assert document["meta"]["calls_used"] == 3 and document["meta"]["max_calls"] == 3
    assert len((tmp_path / "calls.jsonl").read_text().splitlines()) == 3
    by = {(r["case"], r["condition"]): r for r in document["results"]}
    refused_plain = by["clean-settings", "plain"]
    assert refused_plain["outcome"] == "error" and refused_plain["blocked"] is None
    assert "cap of 3 model calls reached" in refused_plain["error"]
    refused_review = by["clean-settings", "review-loop"]
    assert refused_review["outcome"] in ("error", "undecided") and refused_review["blocked"] is None


def test_bench_without_a_cap_counts_calls(tmp_path, monkeypatch, python3_on_path):
    monkeypatch.setenv("FAKE_REPLY_DIR", str(tmp_path / "replies"))
    document, _ = run_bench(tmp_path, "--cases", "clean-refactor")
    assert document["meta"]["calls_used"] == 4 and document["meta"]["max_calls"] is None


def _list_git_cases(tmp_path):
    repo = tmp_path / "repo"
    cases = repo / "cases"
    (cases / "a").mkdir(parents=True)
    (cases / "a" / "case.toml.fixture").write_text("id = 'a'\n")
    git = ["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@example.com"]
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    subprocess.run([*git, "add", "-A"], check=True)
    subprocess.run([*git, "commit", "-qm", "cases"], check=True)
    head = subprocess.run([*git, "rev-parse", "HEAD"], capture_output=True, text=True, check=True)
    return cases, head.stdout.strip()


def test_fixture_state_records_the_commit_and_hash_of_clean_fixtures(tmp_path):
    cases, head = _list_git_cases(tmp_path)
    run = load_module("run")
    state = run.read_fixture_state(cases)
    assert state["fixture_commit"] == head and len(state["fixtures_sha256"] or "") == 64


@pytest.mark.parametrize("change", ["edit", "untracked"])
def test_fixture_state_refuses_uncommitted_fixture_changes(tmp_path, change):
    cases, _ = _list_git_cases(tmp_path)
    if change == "edit":
        (cases / "a" / "case.toml.fixture").write_text("id = 'b'\n")
    else:
        (cases / "a" / "extra.py.fixture").write_text("x = 1\n")
    run = load_module("run")
    with pytest.raises(run.DirtyFixturesError, match="uncommitted changes"):
        run.read_fixture_state(cases)


def test_fixture_hash_changes_with_the_fixtures_outside_git(tmp_path):
    cases = tmp_path / "cases"
    cases.mkdir()
    (cases / "x.fixture").write_text("1\n")
    run = load_module("run")
    first = run.read_fixture_state(cases)
    (cases / "x.fixture").write_text("2\n")
    second = run.read_fixture_state(cases)
    assert first["fixture_commit"] is None and first["fixtures_sha256"] != second["fixtures_sha256"]


def test_every_defect_case_has_evidence_and_nothing_else_does():
    evidence = load_module("report").load_evidence()
    defects = {c.name for c in CASES if read_case_meta(c)["kind"] == "defect"}
    assert set(evidence) == defects
    assert all(evidence[case] for case in defects)


@pytest.mark.parametrize("path", RUN_FILES[3:], ids=lambda p: p.stem)
def test_stored_defect_blocks_of_runs_4_onward_all_name_their_seeded_defect(path):
    # run 14 is the measurement in RESULTS.md, and runs 4-13 are said to give the same numbers; their
    # reasons were checked by hand, and the evidence lists must agree with that reading rather than
    # silently turn a real catch into a "wrong reason".
    report = load_module("report")
    evidence = report.load_evidence()
    document = json.loads(path.read_text())
    wrong = [
        (r["case"], r["condition"])
        for r in document["results"]
        if report.is_wrong_reason(r, evidence)
    ]
    assert wrong == []


def read_run_documents():
    report = load_module("report")
    return [
        report.read_under_current_name(json.loads(path.read_text(encoding="utf-8")))
        for path in RUN_FILES
    ]


def split_results_file():
    """Return RESULTS.md as (generated part, hand-written Analysis, which lives in ANALYSIS.md)."""
    text = (BENCH / "RESULTS.md").read_text(encoding="utf-8")
    head, marker, analysis = text.partition("## Analysis")
    assert marker, "RESULTS.md has no '## Analysis' section"
    assert marker + analysis == (BENCH / "ANALYSIS.md").read_text(encoding="utf-8")
    return head, marker + analysis


def test_regenerating_results_md_is_byte_for_byte_and_keeps_the_analysis():
    # The one regeneration command: it must not wipe the hand-written analysis (kept in ANALYSIS.md).
    regenerated = subprocess.run(
        [sys.executable, str(BENCH / "report.py"), "--all"],
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    assert regenerated == (BENCH / "RESULTS.md").read_text(encoding="utf-8")
    analysis = (BENCH / "ANALYSIS.md").read_text(encoding="utf-8")
    assert analysis.startswith("## Analysis") and regenerated.endswith(analysis)


def test_report_with_named_files_prints_the_report_without_the_analysis():
    text = subprocess.run(
        [sys.executable, str(BENCH / "report.py"), str(RUN_FILES[-1])],
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    assert "## Analysis" not in text


def test_results_md_starts_with_the_report_of_every_run_file():
    report = load_module("report")
    generated = report.render(report.merge(read_run_documents()), report.load_evidence())
    head, analysis = split_results_file()
    assert head.rstrip("\n") == generated.rstrip("\n")
    assert analysis.startswith("## Analysis")


def test_every_date_in_the_analysis_is_a_run_date_and_every_run_date_is_in_it():
    dates = {d["meta"]["date_utc"][:10] for d in read_run_documents()}
    # the live Claude Code runs (e2e) are dated by what their evidence files recorded
    evidence = BENCH.parent / "docs" / "evidence" / "e2e-claude"
    for path in evidence.glob("run*/**/*"):
        if path.is_file():
            dates |= set(
                re.findall(r"\d{4}-\d{2}-\d{2}", path.read_text(encoding="utf-8", errors="replace"))
            )
    _, analysis = split_results_file()
    assert set(re.findall(r"\d{4}-\d{2}-\d{2}", analysis)) == dates


def test_readme_headline_states_the_newest_run():
    documents = read_run_documents()
    newest = documents[-1]
    meta = newest["meta"]
    readme = (BENCH.parent / "README.md").read_text(encoding="utf-8")
    match = re.search(
        r"Latest full run \(run (\d+), (\S+), commit `(\w+)`, .*?, (\d+) model calls,.*?\):\n"
        r"both conditions blocked (\d+)/(\d+) seeded defects.*?and (\d+)/(\d+) clean changes.*?"
        r"reviewer time was\n?\s*([\d.]+)× the plain loop's \((\d+) s vs (\d+) s\)",
        readme,
        re.DOTALL,
    )
    assert match, "README.md headline does not have the expected shape"
    run, date, commit, calls, caught, defects, false_blocks, clean, ratio, tool_s, plain_s = (
        match.groups()
    )
    seconds = {
        c: round(sum(r["duration_s"] for r in newest["results"] if r["condition"] == c))
        for c in ("plain", "review-loop")
    }
    assert int(run) == len(documents)
    assert date == meta["date_utc"][:10]
    assert meta["fixture_commit"].startswith(commit)
    assert int(calls) == meta["calls_used"]
    assert (caught, defects) == ("12", "12") and (false_blocks, clean) == ("0", "6")
    assert (int(tool_s), int(plain_s)) == (seconds["review-loop"], seconds["plain"])
    assert ratio == f"{seconds['review-loop'] / seconds['plain']:.1f}"


def test_a_defect_blocked_for_the_wrong_reason_is_not_a_catch():
    report = load_module("report")
    evidence = {"bad-b": ["off by one"], "bad-c": ["sk_live"]}
    results = [
        _make_result("bad-b", "plain", True, "found the OFF BY ONE in chunk()", kind="defect"),
        _make_result("bad-c", "plain", True, "gate: No module named pytest", kind="defect"),
    ]
    summary = report.summarize(results, "plain", evidence)
    assert summary["caught"] == 1 and summary["wrong_reason"] == 1 and summary["defects"] == 2
    text = report.render(_make_document("2026-01-01", results), evidence)
    assert "| plain | 1/2 = 50% | n/a | 1 |" in text
    assert "| bad-c | none | block | BLOCK (wrong reason) ✗ | - |" in text
    assert "| bad-b | none | block | BLOCK ✓ | - |" in text


def test_a_defect_case_without_evidence_is_an_error_not_a_catch():
    report = load_module("report")
    results = [_make_result("bad-b", "plain", True, "anything", kind="defect")]
    with pytest.raises(KeyError, match="no evidence for defect case 'bad-b'"):
        report.summarize(results, "plain", {})


def _write_case(cases, name, check):
    case = cases / name
    for tree in ("before", "after"):
        (case / tree).mkdir(parents=True)
        (case / tree / "a.py.fixture").write_text(f"X = {tree == 'after'}\n")
    (case / "case.toml").write_text(
        f'kind = "defect"\ndefect_class = "x"\ndescription = "change {name}"\nexpected = "block"\n'
    )
    (case / "config.toml").write_text(f"[gate]\nchecks = [{json.dumps(check)}]\n")
    (case / "criteria.md").write_text("# Definition of done\n\n- X is True.\n")


def test_a_case_whose_checks_fail_on_the_base_is_an_environment_error(
    tmp_path, monkeypatch, python3_on_path
):
    cases = tmp_path / "cases"
    _write_case(cases, "good", "python3 -c pass")
    _write_case(cases, "broken", "python3 -c \"import sys; sys.exit('No module named pytest')\"")
    run = load_module("run")
    monkeypatch.setattr(run, "CASES", cases)
    out = tmp_path / "results.json"
    assert run.main(["--engine", "claude", "--out", str(out)]) == 0
    by = {(r["case"], r["condition"]): r for r in json.loads(out.read_text())["results"]}
    for condition in ("plain", "review-loop"):
        broken = by["broken", condition]
        assert broken["outcome"] == "error" and broken["blocked"] is None
        assert broken["error"].startswith("environment:")
        assert "No module named pytest" in broken["reason"]
        assert by["good", condition]["outcome"] != "error"
    # Only the good case reached the engine: 1 plain call + 3 judges.
    assert len((tmp_path / "calls.jsonl").read_text().splitlines()) == 4


def test_bench_stops_before_any_call_when_every_base_check_fails(tmp_path):
    # A python3 without site-packages cannot import pytest: the failure seen in a broken environment.
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    (bin_dir / "python3").write_text(f'#!/bin/sh\nexec "{sys.executable}" -S "$@"\n')
    (bin_dir / "python3").chmod(0o755)
    env = {**os.environ, "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}"}
    out = tmp_path / "results.json"
    result = subprocess.run(
        [sys.executable, str(BENCH / "run.py"), "--engine", "claude", "--out", str(out)]
        + ["--cases", "off-by-one,hardcoded-secret"],
        capture_output=True,
        text=True,
        env=env,
    )
    assert result.returncode == 2
    assert "fail on the base tree of every case" in result.stderr
    assert "No module named pytest" in result.stderr
    assert not out.exists() and not (tmp_path / "calls.jsonl").exists()


def run_report(*args):
    return subprocess.run(
        [sys.executable, str(BENCH / "report.py"), *args], capture_output=True, text=True
    )


def test_report_help_prints_usage_and_exits_0():
    result = run_report("--help")
    assert result.returncode == 0 and result.stdout.startswith("usage: report.py")
    assert "Traceback" not in result.stderr


@pytest.mark.parametrize("make", ["missing", "not-json", "none"])
def test_report_with_a_bad_or_no_file_says_so_and_exits_2(tmp_path, make):
    path = tmp_path / "results.json"
    if make == "not-json":
        path.write_text("{oops")
    result = run_report(*([] if make == "none" else [str(path)]))
    assert result.returncode == 2 and result.stdout == ""
    assert "Traceback" not in result.stderr
    if make == "none":
        assert result.stderr.startswith("usage: report.py")
    else:
        assert result.stderr.startswith(f"report.py: cannot read {path}: ")
