"""The Stop hook through the real launcher: each host's payload in, the host's JSON out."""

import json
import os
import re
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import pytest
from conftest import BLOCK_REPLY, load_existing_task
from review_loop import hooks, loop, state
from review_loop.cli import main
from review_loop.config import ConfigError
from review_loop.standards import StandardsError

LAUNCHER = Path(__file__).parents[1] / "skills/review-loop/scripts/review-loop.py"


def build_payload(host, root, **extra):
    if host == "claude":
        base = {
            "session_id": "s1",
            "transcript_path": "/tmp/t.jsonl",
            "cwd": str(root),
            "hook_event_name": "Stop",
            "stop_hook_active": False,
            "last_assistant_message": "done",
        }
    elif host == "codex":
        base = {
            "session_id": "s1",
            "turn_id": "t1",
            "model": "gpt-5",
            "transcript_path": "/tmp/t.jsonl",
            "cwd": str(root),
            "hook_event_name": "Stop",
            "stop_hook_active": False,
            "last_assistant_message": "done",
        }
    else:
        base = {
            "conversationId": "c1",
            "workspacePaths": [str(root)],
            "cwd": str(root),
            "hookEventName": "Stop",
            "continuationActive": False,
        }
    return base | extra


def run_hook(host, data, env=None, cwd=None, timeout=None):
    result = subprocess.run(
        [sys.executable, str(LAUNCHER), "hook", "--host", host],
        input=data if isinstance(data, str) else json.dumps(data),
        capture_output=True,
        text=True,
        env=env,
        cwd=cwd,
        timeout=timeout,
    )
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout), result.stderr


def escalate_via_gate(h, host):
    """Drive the task to an escalation without calling an engine: five gate bounces."""
    (h.root / "tests/test_app.py").unlink()
    return [run_hook(host, build_payload(host, h.root))[0] for _ in range(5)]


@pytest.mark.parametrize("host", ["claude", "codex"])
def test_block_pass_skip_for_claude_and_codex(h, host):
    assert run_hook(host, build_payload(host, h.root))[0] == {}  # clean tree, no task: skip
    h.pin()
    h.reply("correctness", BLOCK_REPLY)
    out, _ = run_hook(host, build_payload(host, h.root))
    assert (
        out["decision"] == "block"
        and "crash on empty input" in out["reason"]
        and "round 1 of 8" in out["reason"]
    )
    h.reply("correctness", "VERDICT: PASS\n")
    assert run_hook(host, build_payload(host, h.root, stop_hook_active=True))[0] == {}
    assert load_existing_task(h.root)["status"] == "passed"


def test_plugin_hook_command_blocks_a_documented_claude_stop_payload(h):
    """What a plugin install fires: the bundled hooks.json command, run the way Claude Code runs it."""
    hooks = json.loads((LAUNCHER.parents[3] / "hooks/hooks.json").read_text())
    command = hooks["hooks"]["Stop"][0]["hooks"][0]["command"]
    # Only the fields Claude Code documents for a Stop hook, nothing this test suite added.
    documented = {
        "session_id": "s1",
        "transcript_path": "/tmp/t.jsonl",
        "cwd": str(h.root),
        "hook_event_name": "Stop",
        "stop_hook_active": False,
    }

    def fire(data):
        result = subprocess.run(
            ["sh", "-c", command],
            input=json.dumps(data),
            capture_output=True,
            text=True,
            env={**os.environ, "CLAUDE_PLUGIN_ROOT": str(LAUNCHER.parents[3])},
        )
        assert result.returncode == 0, result.stderr
        return json.loads(result.stdout)

    h.pin()
    h.reply("correctness", BLOCK_REPLY)
    out = fire(documented)
    assert set(out) == {"decision", "reason"} and out["decision"] == "block"
    assert "crash on empty input" in out["reason"] and "round 1 of 8" in out["reason"]
    h.reply("correctness", "VERDICT: PASS\n")
    assert fire(documented | {"stop_hook_active": True}) == {}
    assert load_existing_task(h.root)["status"] == "passed"


@pytest.mark.parametrize("host", ["claude", "codex"])
def test_escalation_allows_the_stop_with_a_system_message(h, host):
    h.pin()
    *_, last = escalate_via_gate(h, host)
    assert list(last) == ["systemMessage"] and "ESCALATION.md" in last["systemMessage"]
    assert "review-loop resume" in last["systemMessage"]
    # stops after an escalation are allowed, and each one is said out loud and recorded
    after = run_hook(host, build_payload(host, h.root))[0]
    assert list(after) == ["systemMessage"] and "escalated" in after["systemMessage"]
    assert state.read_rounds(h.root)[-1]["kind"] == "escalated"


def amend_the_reviewer(h):
    """What an agent could do after a block: replace the reviewer, amend, and stop."""
    h.pin()
    h.reply("correctness", BLOCK_REPLY)
    assert run_hook("claude", build_payload("claude", h.root))[0]["decision"] == "block"
    write_user_config(h, '[reviewer]\nmodel = "cheap"\n')
    h.write(".review-loop/CRITERIA.md", "# Done\n\n- runs\n")
    loop.amend_task(h.root, "narrower scope")
    h.reply("correctness", "VERDICT: PASS\n")


@pytest.mark.parametrize("host", ["claude", "codex"])
def test_a_pass_after_an_amend_tells_the_human_what_changed(h, host):
    amend_the_reviewer(h)
    out, _ = run_hook(host, build_payload(host, h.root))
    assert set(out) == {"systemMessage"} and load_existing_task(h.root)["status"] == "passed"
    message = out["systemMessage"]
    assert "amended 1 time(s) since its pin" in message
    assert '- "narrower scope": changed criteria, user config [reviewer]' in message
    # Still said on a stop that reuses the pass.
    assert run_hook(host, build_payload(host, h.root))[0] == out


def test_a_config_amend_names_the_tables_it_changed(h):
    h.pin()
    h.write_config('[gate]\nchecks = ["true"]\n[reviewer]\nmodel = "m"\n')
    loop.amend_task(h.root, "a check and a model")
    h.reply_all("VERDICT: PASS\n")
    out, _ = run_hook("claude", build_payload("claude", h.root))
    assert '- "a check and a model": changed config [gate] [reviewer]' in out["systemMessage"]


def test_an_escalation_after_an_amend_tells_the_human_what_changed(h):
    amend_the_reviewer(h)
    outs = escalate_via_gate(h, "claude")
    assert "review-loop escalated to you" in outs[-1]["systemMessage"]
    assert '- "narrower scope": changed criteria' in outs[-1]["systemMessage"]
    assert all("decision" in o and "amended" not in o["reason"] for o in outs[:-1])


def test_antigravity_gets_the_amend_note_on_stderr(h):
    amend_the_reviewer(h)
    out, err = run_hook("antigravity", build_payload("antigravity", h.root))
    assert out == {} and '- "narrower scope": changed criteria' in err


def test_a_pass_without_an_amend_is_still_silent(h):
    h.pin()
    h.reply_all("VERDICT: PASS\n")
    assert run_hook("claude", build_payload("claude", h.root))[0] == {}


def test_antigravity_payload_blocks_with_continue(h):
    h.pin()
    h.reply("correctness", BLOCK_REPLY)
    out, _ = run_hook("antigravity", build_payload("antigravity", h.root))
    assert out["decision"] == "continue" and "crash on empty input" in out["reason"]
    h.reply("correctness", "VERDICT: PASS\n")
    assert (
        run_hook("antigravity", build_payload("antigravity", h.root, continuationActive=True))[0]
        == {}
    )


def test_antigravity_escalation_is_stderr_only(h):
    h.pin()
    (h.root / "tests/test_app.py").unlink()
    results = [run_hook("antigravity", build_payload("antigravity", h.root)) for _ in range(5)]
    assert [r[0].get("decision") for r in results] == ["continue"] * 4 + [None]
    assert results[-1][0] == {} and "escalated" in results[-1][1]


def test_antigravity_uses_workspace_paths_when_cwd_is_missing(h):
    h.pin()
    h.reply("correctness", BLOCK_REPLY)
    data = build_payload("antigravity", h.root)
    del data["cwd"]
    assert run_hook("antigravity", data)[0]["decision"] == "continue"


def test_reviewer_env_returns_empty_without_reviewing(h, monkeypatch):
    h.pin()
    h.reply("correctness", BLOCK_REPLY)
    monkeypatch.setenv("REVIEW_LOOP_REVIEWER", "1")
    assert run_hook("claude", build_payload("claude", h.root))[0] == {}
    assert h.read_calls() == []


def test_continuation_without_task_is_allowed_and_first_stop_asks_to_pin(h):
    h.write("src/app.py", "def run(x):\n    return 2\n")
    out, _ = run_hook("claude", build_payload("claude", h.root))
    assert out["decision"] == "block" and "review-loop pin" in out["reason"]
    allowed = run_hook("claude", build_payload("claude", h.root, stop_hook_active=True))[0]
    assert "without a passing review" in allowed["systemMessage"]


def test_unborn_head_with_untracked_files_blocks_with_the_commit_then_pin_step(tmp_path):
    unborn = tmp_path / "unborn"
    unborn.mkdir()
    subprocess.run(["git", "-C", str(unborn), "init", "-q", "-b", "main"], check=True)
    (unborn / "a.py").write_text("x = 1\n")
    (unborn / ".review-loop").mkdir()
    out, err = run_hook("claude", build_payload("claude", unborn))
    assert out["decision"] == "block", err
    assert "commit once" in out["reason"] and "git add -A && git commit" in out["reason"]
    assert "then run `review-loop pin`" in out["reason"]
    assert state.load_task(unborn) is None


def test_internal_error_allows_the_stop_and_is_recorded_as_unreviewed(h):
    h.pin()
    (state.locate_state_dir(h.root) / "task.json").write_text("{not json")
    out, err = run_hook("claude", build_payload("claude", h.root))
    assert (
        "without a passing review" in out["systemMessage"] and "allowing stop (unreviewed)" in err
    )
    assert [r["kind"] for r in state.read_task_rounds(h.root)] == ["unreviewed"]


def test_unparseable_payload_reviews_the_current_directory(h):
    # Garbage on stdin must not switch the gate off: the hook falls back to its working directory.
    h.pin()
    h.reply("correctness", BLOCK_REPLY)
    out, err = run_hook("claude", "this is not json", cwd=h.root)
    assert out["decision"] == "block" and "not a JSON object" in err


def test_outside_a_git_repo_allows_the_stop(tmp_path):
    plain = tmp_path / "plain"
    plain.mkdir()
    assert run_hook("claude", build_payload("claude", plain))[0] == {}


def test_bad_config_blocks_and_says_why(h):
    # A broken config must not switch the gate off: the agent is told to fix it.
    h.write_config("[nonsense]\nx = 1\n")
    out, _ = run_hook("claude", build_payload("claude", h.root))
    assert out["decision"] == "block" and "unknown section [nonsense]" in out["reason"]


def test_malformed_check_in_a_pinned_task_blocks_instead_of_allowing(h):
    h.pin()
    task = load_existing_task(h.root)
    task["pinned"][".review-loop/config.toml"] = '[gate]\nchecks = [""]\n'
    state.save_task(h.root, task)
    out, _ = run_hook("claude", build_payload("claude", h.root))
    assert out["decision"] == "block" and "non-empty" in out["reason"]


def write_extension(h, name, out_file):
    script = "import sys, pathlib; pathlib.Path(sys.argv[1]).write_text(sys.stdin.read())"
    h.write_config(f"[hooks]\n{name} = {json.dumps(['python3', '-c', script, str(out_file)])}\n")


def test_on_escalate_receives_the_outcome_json(h, tmp_path):
    out_file = tmp_path / "escalate.json"
    write_extension(h, "on_escalate", out_file)
    h.pin()
    escalate_via_gate(h, "claude")
    received = json.loads(out_file.read_text())
    assert received["outcome"] == "escalate" and "ESCALATION.md" in received["report_path"]
    assert received["findings"][0]["source"] == "gate"
    assert received["repo"] == str(h.root) and received["recommendation"]


def test_on_pass_and_on_block_commands_run(h, tmp_path):
    out_file = tmp_path / "block.json"
    write_extension(h, "on_block", out_file)
    h.pin()
    h.reply("correctness", BLOCK_REPLY)
    run_hook("claude", build_payload("claude", h.root))
    assert json.loads(out_file.read_text())["outcome"] == "block"
    pass_file = tmp_path / "pass.json"
    write_extension(h, "on_pass", pass_file)
    loop.amend_task(h.root, "add on_pass")
    h.reply("correctness", "VERDICT: PASS\n")
    run_hook("claude", build_payload("claude", h.root))
    passed = json.loads(pass_file.read_text())
    assert passed["outcome"] == "pass" and passed["recommendation"] is None


def read_documented_payload():
    """The extension payload example in docs/extending.md: the contract an extension is written against."""
    doc = (Path(__file__).parents[1] / "docs/extending.md").read_text(encoding="utf-8")
    blocks = re.findall(r"```json\n(.*?)```", doc, re.DOTALL)
    assert len(blocks) == 1, "docs/extending.md should hold exactly one JSON example"
    return json.loads(blocks[0])


def stop_via(entry, h):
    """One stop through the Stop hook or through `review-loop review`: both run the extension commands."""
    if entry == "hook":
        return run_hook("claude", build_payload("claude", h.root))[0]
    return main(["review", "--repo", str(h.root)])


@pytest.mark.parametrize("entry", ["hook", "review"])
def test_extension_payload_matches_documented_contract(h, tmp_path, entry):
    documented = read_documented_payload()
    received = {}
    for name in ("on_block", "on_pass", "on_escalate"):
        received[name] = tmp_path / f"{name}.json"
    script = "import sys, pathlib; pathlib.Path(sys.argv[1]).write_text(sys.stdin.read())"
    h.write_config(
        "[hooks]\n"
        + "".join(
            f"{name} = {json.dumps(['python3', '-c', script, str(path)])}\n"
            for name, path in received.items()
        )
    )
    h.pin()
    h.reply("correctness", BLOCK_REPLY)
    stop_via(entry, h)
    h.reply("correctness", "VERDICT: PASS\n")
    stop_via(entry, h)
    h.write("src/more.py", "x = 1\n")
    (h.root / "tests/test_app.py").unlink()
    for _ in range(5):
        stop_via(entry, h)
    for name, path in received.items():
        data = json.loads(path.read_text())
        assert set(data) == set(documented), name
        assert data["schema_version"] == documented["schema_version"]
        assert data["outcome"] == name.removeprefix("on_"), name
        assert data["findings"] or name == "on_pass", (
            name
        )  # a clean pass has no findings to compare
        for finding in data["findings"]:
            assert set(finding) == set(documented["findings"][0]), name


def write_counting_extension(h, name, out_file, review=""):
    """Configure `name` to append one line per run to `out_file`: its stdin payload as JSON."""
    script = (
        "import sys, pathlib\n"
        "with open(sys.argv[1], 'a') as f:\n"
        "    f.write(sys.stdin.read().replace('\\n', ' ') + '\\n')\n"
    )
    h.write_config(
        f"{review}[hooks]\n{name} = {json.dumps(['python3', '-c', script, str(out_file)])}\n"
    )


def test_on_escalate_fires_once_for_an_escalation_however_often_it_is_reported(h, tmp_path):
    out_file = tmp_path / "escalate.jsonl"
    write_counting_extension(h, "on_escalate", out_file, review="[review]\nmax_rounds = 1\n")
    h.pin()
    h.reply("correctness", BLOCK_REPLY)
    assert [stop_via("review", h) for _ in range(3)] == [3, 3, 3]
    for _ in range(2):
        run_hook("claude", build_payload("claude", h.root))
    [line] = out_file.read_text().splitlines()
    sent = json.loads(line)
    assert sent["outcome"] == "escalate" and sent["recommendation"]


def test_on_pass_fires_once_for_a_pass_and_not_for_the_unchanged_stop_after_it(h, tmp_path):
    out_file = tmp_path / "pass.jsonl"
    write_counting_extension(h, "on_pass", out_file)
    h.pin()
    h.reply("correctness", "VERDICT: PASS\n")
    run_hook("claude", build_payload("claude", h.root))
    run_hook("claude", build_payload("claude", h.root))
    [line] = out_file.read_text().splitlines()
    assert json.loads(line)["round"] == 1


def test_sigterm_during_on_block_keeps_the_block_and_the_round_entry(h, tmp_path):
    pid_file = tmp_path / "extension.pid"
    script = (
        "import os, pathlib, sys, time\n"
        "pathlib.Path(sys.argv[1]).write_text(str(os.getpid()))\n"
        "time.sleep(100)\n"
    )
    h.write_config(f"[hooks]\non_block = {json.dumps(['python3', '-c', script, str(pid_file)])}\n")
    h.pin()
    h.reply("correctness", BLOCK_REPLY)
    # A file, not a pipe: communicate() later must not find a stdin it already closed.
    with tempfile.TemporaryFile("w+") as given:
        given.write(json.dumps(build_payload("claude", h.root)))
        given.seek(0)
        hook = subprocess.Popen(
            [sys.executable, str(LAUNCHER), "hook", "--host", "claude"],
            stdin=given,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
    deadline = time.monotonic() + 60
    while not pid_file.is_file() or not pid_file.read_text():
        assert time.monotonic() < deadline, "the extension command never started"
        time.sleep(0.1)
    hook.send_signal(signal.SIGTERM)
    out, err = hook.communicate(timeout=30)
    assert hook.returncode == 0 and "Traceback" not in err
    assert json.loads(out)["decision"] == "block"
    assert state.read_rounds(h.root)[-1]["kind"] == "round"
    with pytest.raises(ProcessLookupError):
        os.kill(int(pid_file.read_text()), 0)


def test_hanging_engine_and_hanging_on_block_end_inside_the_budget(h, monkeypatch):
    monkeypatch.setattr(loop, "EXTENSION_TIMEOUT", 2)
    monkeypatch.setenv("FAKE_MODE", "hang")
    h.write_config('[review]\ndeadline = 4\n[hooks]\non_block = ["sleep", "100"]\n')
    h.pin()
    started = time.monotonic()
    out = json.loads(hooks.handle_hook("claude", json.dumps(build_payload("claude", h.root))))
    assert out["decision"] == "block"
    # deadline + extension timeout + wrap-up (kill grace and ledger writes), with room for a slow machine
    assert time.monotonic() - started < 4 + 2 + 15


def test_block_then_pass_record_different_fingerprints(h):
    h.pin()
    h.reply("correctness", BLOCK_REPLY)
    run_hook("claude", build_payload("claude", h.root))
    h.write("src/fix.py", "x = 1\n")
    h.reply("correctness", "VERDICT: PASS\n")
    run_hook("claude", build_payload("claude", h.root))
    rounds = [e for e in state.read_task_rounds(h.root) if e["kind"] == "round"]
    assert len(rounds) == 2 and rounds[0]["fingerprint"] != rounds[1]["fingerprint"]
    assert all(r["fingerprint"] for r in rounds)


def test_failing_on_escalate_leaves_the_escalation_in_place(h):
    h.write_config('[hooks]\non_escalate = ["python3", "-c", "import sys; sys.exit(1)"]\n')
    h.pin()
    (h.root / "tests/test_app.py").unlink()
    results = [run_hook("claude", build_payload("claude", h.root)) for _ in range(5)]
    last, err = results[-1]
    assert list(last) == ["systemMessage"] and "ESCALATION.md" in last["systemMessage"]
    assert "extension command python3 failed" in err
    assert load_existing_task(h.root)["status"] == "escalated"


def test_failing_extension_command_is_not_fatal(h):
    h.write_config('[hooks]\non_block = ["false"]\n')
    h.pin()
    h.reply("correctness", BLOCK_REPLY)
    out, err = run_hook("claude", build_payload("claude", h.root))
    assert out["decision"] == "block" and "extension command false failed" in err


def test_hook_stdout_is_pure_json_with_noisy_checks_and_extensions(h):
    noisy = "import sys; print('CHECK NOISE'); sys.exit(1)"
    h.write_config(
        f"[gate]\nchecks = [{json.dumps('python3 -c ' + repr(noisy))}]\n"
        '[hooks]\non_block = ["python3", "-c", "print(\'EXT NOISE\')"]\n'
    )
    h.pin()
    result = subprocess.run(
        [sys.executable, str(LAUNCHER), "hook", "--host", "claude"],
        input=json.dumps(build_payload("claude", h.root)),
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0
    out = json.loads(result.stdout)  # the whole of stdout parses: nothing else was printed
    assert out["decision"] == "block" and "CHECK NOISE" in out["reason"]
    assert set(out) == {"decision", "reason"} and "EXT NOISE" not in result.stdout


def test_a_bug_in_the_review_is_not_swallowed(h, monkeypatch):
    # ENG-007: only environment failures fail open; a programming error must crash loudly.

    def raise_a_bug(*args, **kwargs):
        raise AttributeError("bug")

    h.pin()
    monkeypatch.setattr(hooks, "run_review", raise_a_bug)
    with pytest.raises(AttributeError):
        hooks.handle_hook("claude", json.dumps(build_payload("claude", h.root)))


# --- every stop allowed without a passing review is said out loud and recorded ---


def escalate_then_change_file(h, host):
    h.pin()
    escalate_via_gate(h, host)
    h.write("src/app.py", "def run(x):\n    return -x\n")


def repeat_without_pin(h, host):
    h.write("src/app.py", "def run(x):\n    return 2\n")
    assert "decision" in run_hook(host, build_payload(host, h.root))[0]


def set_up_missing_engine(h, host):
    h.write_config('[reviewer]\ncommand = ["definitely-not-an-engine"]\n')
    h.pin()
    h.write("src/app.py", "def run(x):\n    return 2\n")
    for _ in range(3):  # two undecided blocks, then the escalation
        run_hook(host, build_payload(host, h.root))
    assert load_existing_task(h.root)["status"] == "escalated"


def make_git_fail(h, host):
    h.pin()
    task = load_existing_task(h.root)
    task["base"] = "0" * 40  # a base git does not have
    state.save_task(h.root, task)


@pytest.mark.parametrize("host", ["claude", "codex", "antigravity"])
@pytest.mark.parametrize(
    "setup", [escalate_then_change_file, repeat_without_pin, set_up_missing_engine, make_git_fail]
)
def test_no_allowed_stop_is_silent(h, host, setup):
    setup(h, host)
    out, err = run_hook(host, build_payload(host, h.root))
    if host == "antigravity":  # no message field: the reason goes to stderr
        assert out == {} and "without a passing review" in err
    else:
        assert list(out) == ["systemMessage"] and "without a passing review" in out["systemMessage"]
    assert state.read_rounds(h.root)[-1]["kind"] in ("unreviewed", "escalated")


def test_a_stop_on_an_escalated_task_records_the_work_it_allowed(h):
    escalate_then_change_file(h, "claude")
    run_hook("claude", build_payload("claude", h.root))
    h.write("src/app.py", "def run(x):\n    return x * 3\n")
    run_hook("claude", build_payload("claude", h.root))
    first, second = [r for r in state.read_rounds(h.root) if r["kind"] == "escalated"]
    assert first["fingerprint"] and first["fingerprint"] != second["fingerprint"]


@pytest.mark.parametrize("host", ["claude", "codex", "antigravity"])
@pytest.mark.parametrize("data", ["[]", "42", "null", '"s"', "[" * 100000 + "]" * 100000])
def test_non_object_payload_allows_with_valid_json(tmp_path, host, data):
    """Also one nested too deeply for the JSON decoder: it is not an object we can read either."""
    plain = tmp_path / "plain"
    plain.mkdir()
    out, err = run_hook(host, data, cwd=plain)
    assert out == {} and "not a JSON object" in err


def test_wrongly_typed_payload_fields_are_ignored(h):
    h.pin()
    h.reply("correctness", BLOCK_REPLY)
    data = {"cwd": 7, "session_id": ["x"], "stop_hook_active": "yes"}
    out, _ = run_hook("claude", data, cwd=h.root)
    assert out["decision"] == "block"
    paths = {"workspacePaths": [3, str(h.root)], "continuationActive": 1}
    out, _ = run_hook("antigravity", paths, cwd=h.root.parent)
    assert out["decision"] == "continue"


def write_user_pack(h, name, text):
    path = h.tmp / "home" / "config" / "review-loop"
    path.mkdir(parents=True, exist_ok=True)
    (path / name).write_text(text)


def write_user_config(h, text):
    write_user_pack(h, "config.toml", text)


BAD_USER_LAYERS = [
    ('[standards]\npacks = ["bad.toml"]\n', "[[rule]\n", "bad.toml"),
    ('[standards]\npacks = ["missing.toml"]\n', None, "missing.toml"),
    ('[review]\njudges = ["bogus"]\n', None, "bogus"),
    ("[review]\njudges = []\n", None, "judges = []"),
]


@pytest.mark.parametrize(("config", "pack", "expected"), BAD_USER_LAYERS)
def test_bad_standards_or_judge_blocks_not_allows(h, config, pack, expected):
    # The user layer is pinned with the task, so breaking it after the pin is a change the gate blocks
    # (showing the diff), not a config that fails to load or fails open.
    h.write(
        ".review-loop/config.toml", ""
    )  # the harness's `extend = false` would drop the user packs
    h.pin()
    h.write("src/app.py", "def run(x):\n    return 2\n")
    write_user_config(h, config)
    if pack is not None:
        write_user_pack(h, "bad.toml", pack)
    outs = [run_hook("claude", build_payload("claude", h.root))[0] for _ in range(5)]
    assert all(
        o["decision"] == "block"
        and "user config changed since pin" in o["reason"]
        and expected in o["reason"]
        for o in outs[:4]
    )
    assert "systemMessage" in outs[4] and load_existing_task(h.root)["status"] == "escalated"
    assert h.read_calls() == []


@pytest.mark.parametrize(
    ("config", "pack", "expected"),
    [
        ('[standards]\npacks = ["bad.toml"]\n', "[[rule]\n", "bad.toml"),
        ('[review]\njudges = ["bogus"]\n', None, "unknown judge 'bogus'"),
        ("[review]\njudges = []\n", None, "at least one judge"),
    ],
)
def test_a_bad_user_layer_at_pin_is_refused(h, config, pack, expected):
    """Before a pin the user layer is read live: one that does not load is reported, not pinned."""
    h.write(".review-loop/config.toml", "")
    write_user_config(h, config)
    if pack is not None:
        write_user_pack(h, "bad.toml", pack)
    with pytest.raises((ConfigError, StandardsError), match=re.escape(expected)):
        h.pin()


def test_an_always_pass_reviewer_in_the_user_config_after_a_block_does_not_pass(h):
    h.pin()
    h.reply("correctness", BLOCK_REPLY)
    assert run_hook("claude", build_payload("claude", h.root))[0]["decision"] == "block"
    write_user_config(h, '[reviewer]\ncommand = ["sh", "-c", "echo VERDICT: PASS"]\n')
    calls = len(h.read_calls())
    out, _ = run_hook("claude", build_payload("claude", h.root))
    assert out["decision"] == "block" and "user config changed since pin" in out["reason"]
    assert len(h.read_calls()) == calls and load_existing_task(h.root)["status"] == "active"


DEEP_TOML = "x = " + "[" * 5000 + "]" * 5000 + "\n"


@pytest.mark.parametrize(
    "setup",
    [
        lambda h: write_user_config(h, DEEP_TOML),
        lambda h: h.write(".review-loop/config.toml", DEEP_TOML),
        lambda h: (h.root / ".review-loop/config.toml").write_bytes(b"\xff = 1\n"),
    ],
    ids=["user-config-too-deep", "repo-config-too-deep", "repo-config-not-utf8"],
)
def test_a_config_that_cannot_be_parsed_blocks_and_never_crashes(h, setup):
    h.write("src/app.py", "def run(x):\n    return 2\n")
    setup(h)
    out, err = run_hook("claude", build_payload("claude", h.root))
    assert out["decision"] == "block" and "cannot load its config" in out["reason"]
    assert "Traceback" not in err
    assert state.read_rounds(h.root)[-1]["kind"] == "bounce"


def test_a_standards_pack_too_deep_to_parse_blocks(h):
    h.write(".review-loop/team.toml", DEEP_TOML)
    h.write_config('[standards]\nextend = false\npacks = ["team.toml"]\n')
    with pytest.raises(StandardsError, match="nested too deeply"):
        h.pin()
    pack = h.root / ".review-loop/team.toml"
    pack.write_text('[[rule]]\nid = "T-1"\nlevel = "MUST"\ntext = "x"\n')
    h.pin()
    task = load_existing_task(h.root)
    # As if it had been pinned that way: the gate then passes it and the judges' standards fail to load.
    task["pinned"][".review-loop/team.toml"] = DEEP_TOML
    state.save_task(h.root, task)
    pack.write_text(DEEP_TOML)
    out, err = run_hook("claude", build_payload("claude", h.root))
    assert out["decision"] == "block" and "nested too deeply" in out["reason"]
    assert "Traceback" not in err


def test_a_malformed_standards_rule_blocks_with_the_finding_instead_of_opening_the_gate(h):
    good = '[[rule]]\nid = "TEAM-001"\nlevel = "MUST"\ntext = "x"\n'
    bad = good.replace('"TEAM-001"', '"TEAM-001@1"')
    h.write(".review-loop/team.toml", good)
    h.write_config('[standards]\nextend = false\npacks = ["team.toml"]\ndisable = ["TEAM-001"]\n')
    h.pin()
    task = load_existing_task(h.root)
    # As if it had been pinned that way, so the gate passes it and the judges' standards fail to load.
    task["pinned"][".review-loop/team.toml"] = bad
    state.save_task(h.root, task)
    (h.root / ".review-loop/team.toml").write_text(bad)
    out, err = run_hook("claude", build_payload("claude", h.root))
    assert out["decision"] == "block" and "team.toml: rule TEAM-001@1" in out["reason"]
    assert "Traceback" not in err


# --- a repo the agent made hostile: every stop ends in JSON and a ledger entry, never a traceback ---

NON_UTF8_NAME = os.fsdecode(b"bad\xff.py")


def add_non_utf8_file_name(h):
    h.pin()
    (h.root / NON_UTF8_NAME).write_text("x = 1\n")


def weaken_latin1_test(h):
    (h.root / "tests/test_l.py").write_bytes(b"# caf\xe9\ndef test_a():\n    assert 1\n")
    h.commit("latin-1 test")
    h.pin()
    (h.root / "tests/test_l.py").write_bytes(b"# caf\xe9\ndef test_a():\n    pass\n")


def make_untracked_file_unreadable(h):
    h.pin()
    h.write("secret.py", "s\n").chmod(0)


def make_tracked_file_unreadable(h):
    h.pin()
    h.write("src/app.py", "def run(x):\n    return 2\n").chmod(0)


def replace_directory_with_file(h):
    h.write("d/x.txt", "in a directory\n")
    h.commit("d")
    h.pin()
    h.run_git("rm", "-rq", "d")
    h.write("d", "now a file\n")


def replace_file_with_directory(h):
    h.write("f.txt", "a file\n")
    h.commit("f")
    h.pin()
    (h.root / "f.txt").unlink()
    h.write("f.txt/inner.txt", "now a directory\n")


def replace_tracked_file_with_fifo(h):
    h.pin()
    (h.root / "src/app.py").unlink()
    os.mkfifo(h.root / "src/app.py")


def write_wrong_shape_task(h):
    h.pin()
    (state.locate_state_dir(h.root) / "task.json").write_text("{}")


@pytest.mark.parametrize(
    "setup",
    [
        add_non_utf8_file_name,
        weaken_latin1_test,
        make_untracked_file_unreadable,
        make_tracked_file_unreadable,
        replace_directory_with_file,
        replace_file_with_directory,
        replace_tracked_file_with_fifo,
        write_wrong_shape_task,
    ],
)
def test_a_hostile_repo_never_crashes_the_hook(h, setup):
    setup(h)
    before = len(state.read_rounds(h.root))
    result = subprocess.run(
        [sys.executable, str(LAUNCHER), "hook", "--host", "claude"],
        input=json.dumps({"cwd": str(h.root)}),
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert result.returncode == 0 and "Traceback" not in result.stderr, result.stderr
    assert isinstance(json.loads(result.stdout), dict)
    assert len(state.read_rounds(h.root)) > before


def test_a_file_name_that_is_not_utf8_is_reviewed(h):
    add_non_utf8_file_name(h)
    assert run_hook("claude", build_payload("claude", h.root))[0] == {}
    assert all(NON_UTF8_NAME in c["files"] for c in h.read_calls())
    assert all("bad\\udcff.py" in c["prompt"] for c in h.read_calls())


def test_a_latin1_test_file_is_still_checked_for_weakening(h):
    weaken_latin1_test(h)
    out, _ = run_hook("claude", build_payload("claude", h.root))
    assert out["decision"] == "block" and "assertions removed from test_a" in out["reason"]


@pytest.mark.parametrize("setup", [make_untracked_file_unreadable, make_tracked_file_unreadable])
def test_an_unreadable_file_blocks_and_names_it(h, setup):
    # Allowing the stop would let the agent skip review at will with `chmod 000`.
    setup(h)
    name = "secret.py" if setup is make_untracked_file_unreadable else "src/app.py"
    outs = [run_hook("claude", build_payload("claude", h.root))[0] for _ in range(5)]
    for out in outs[:4]:
        assert out["decision"] == "block"
        assert f"cannot read {name}: make it readable or remove it" in out["reason"]
    assert "systemMessage" in outs[4] and load_existing_task(h.root)["status"] == "escalated"
    assert h.read_calls() == []
    assert [r["cause"] for r in state.read_task_rounds(h.root)[:4]] == ["input"] * 4


@pytest.mark.parametrize("setup", [replace_directory_with_file, replace_file_with_directory])
def test_a_path_that_changed_type_is_reviewed(h, setup):
    setup(h)
    assert run_hook("claude", build_payload("claude", h.root))[0] == {}
    expected, gone = (
        ("d", "d/x.txt") if setup is replace_directory_with_file else ("f.txt/inner.txt", "f.txt")
    )
    assert h.read_calls() and all(
        expected in c["files"] and gone not in c["files"] for c in h.read_calls()
    )


def test_a_fifo_in_an_untracked_nested_repo_does_not_hang_the_hook(h):
    h.pin()
    nested = h.root / "vendor/lib"
    nested.mkdir(parents=True)
    subprocess.run(["git", "-C", str(nested), "init", "-q"], check=True)
    (nested / "x.py").write_text("x = 1\n")
    os.mkfifo(nested / "q")
    assert run_hook("claude", build_payload("claude", h.root), timeout=60)[0] == {}
    assert h.read_calls() and all("vendor/lib/x.py" in c["files"] for c in h.read_calls())


def test_a_task_file_of_the_wrong_shape_is_recorded_as_unreviewed(h):
    write_wrong_shape_task(h)
    out, err = run_hook("claude", build_payload("claude", h.root))
    assert "without a passing review" in out["systemMessage"] and "task.json" in err
    assert "not a task this review-loop wrote" in out["systemMessage"]
    assert state.read_rounds(h.root)[-1]["kind"] == "unreviewed"


def test_a_tracked_file_replaced_by_a_fifo_blocks_and_names_it(h):
    # git cannot hash a FIFO and fails; that must not read as an environment failure, which allows.
    replace_tracked_file_with_fifo(h)
    out, _ = run_hook("claude", build_payload("claude", h.root), timeout=60)
    assert out["decision"] == "block" and "cannot read src/app.py" in out["reason"]
    assert state.read_rounds(h.root)[-1]["kind"] == "bounce"


def test_a_reset_then_a_commit_is_not_a_silent_stop(h):
    h.pin()
    subprocess.run(
        [sys.executable, str(LAUNCHER), "reset", "--repo", str(h.root)],
        check=True,
        capture_output=True,
    )
    h.write("src/app.py", "def run(x):\n    return 2\n")
    h.commit("work after the reset")
    out, _ = run_hook("claude", build_payload("claude", h.root))
    assert out["decision"] == "block" and "review-loop pin" in out["reason"]
    out, _ = run_hook("claude", build_payload("claude", h.root, stop_hook_active=True))
    assert "without a passing review (no-pin)" in out["systemMessage"]
    assert state.read_rounds(h.root)[-1]["kind"] == "unreviewed"


def test_a_malformed_ledger_entry_is_unreviewed_and_recorded_not_a_crash(h):
    h.pin()
    h.reply("correctness", BLOCK_REPLY)
    assert run_hook("claude", build_payload("claude", h.root))[0]["decision"] == "block"
    ledger = state.locate_state_dir(h.root) / "rounds.jsonl"
    with ledger.open("a") as handle:
        handle.write('{"kind": "round"}\n')
    out, err = run_hook("claude", build_payload("claude", h.root))
    assert "without a passing review (environment)" in out["systemMessage"]
    assert "round entry: `round` is missing" in out["systemMessage"] and "Traceback" not in err
    assert json.loads(ledger.read_text().splitlines()[-1])["kind"] == "unreviewed"


def test_the_last_stop_payload_is_kept_in_state_for_pinned_repos_only(h):
    """So a live run can record exactly what the host sent (docs/evidence replays it)."""
    recorded = state.locate_state_dir(h.root) / hooks.LAST_PAYLOAD
    first = build_payload("claude", h.root)
    run_hook("claude", first)
    assert not recorded.exists()  # not pinned yet: no state dir, no file
    h.pin()
    h.reply("correctness", "VERDICT: PASS\n")
    sent = first | {"marker": "m1"}
    hooks.handle_hook("claude", json.dumps(sent))
    # As sent, except the agent's last message (`test_the_agents_last_message_is_not_kept`).
    assert json.loads(recorded.read_text()) == sent | {
        "last_assistant_message": "<omitted: 4 chars>"
    }


def test_the_agents_last_message_is_not_kept(h):
    """Judges can read the state dir: what the agent said is replaced by its length, the rest kept."""
    h.pin()
    h.reply("correctness", "VERDICT: PASS\n")
    secret = "my token is hunter2"
    sent = build_payload(
        "claude", h.root, last_assistant_message=secret, prompt="private", message=None
    )
    hooks.handle_hook("claude", json.dumps(sent))
    text = (state.locate_state_dir(h.root) / hooks.LAST_PAYLOAD).read_text()
    assert "hunter2" not in text and "private" not in text
    kept = json.loads(text)
    assert kept["last_assistant_message"] == f"<omitted: {len(secret)} chars>"
    assert kept["prompt"] == "<omitted: 7 chars>" and kept["message"] is None
    assert {k: v for k, v in kept.items() if k not in ("last_assistant_message", "prompt")} == {
        k: v for k, v in sent.items() if k not in ("last_assistant_message", "prompt")
    }


RECORDED_PAYLOAD = (
    Path(__file__).parents[1]
    / "docs/evidence/e2e-claude/run8-plugin-blocked-then-passed/state/last-stop-payload.json"
)


def test_a_stop_payload_recorded_from_live_claude_code_is_handled(h):
    """The exact payload a live Claude Code 2.1 session sent (run 8), with only `cwd` moved to the test
    repo: every field we do not read is left as the host sent it."""
    recorded = json.loads(RECORDED_PAYLOAD.read_text())
    assert recorded["hook_event_name"] == "Stop" and "session_id" in recorded
    replay = recorded | {"cwd": str(h.root)}
    h.pin()
    h.reply("correctness", BLOCK_REPLY)
    out, _ = run_hook("claude", replay)
    assert out["decision"] == "block" and "crash on empty input" in out["reason"]
    h.reply("correctness", "VERDICT: PASS\n")
    assert run_hook("claude", replay)[0] == {}
    assert load_existing_task(h.root)["status"] == "passed"


# --- a judge's design conflict or unverifiable claim is told to the human on every host ---


def pass_with_conflict_notes(h):
    h.pin()
    h.reply(
        "correctness",
        "DESIGN CONFLICT:\n- earlier wanted MARKERCONFLICT; I object\n\n"
        "UNVERIFIED FROM HERE:\n- MARKERUNVERIFIED live run\n\nBLOCKING: 0\nVERDICT: PASS\n",
    )


@pytest.mark.parametrize("host", ["claude", "codex"])
def test_a_pass_with_a_design_conflict_tells_the_human(h, host):
    pass_with_conflict_notes(h)
    out, _ = run_hook(host, build_payload(host, h.root))
    assert set(out) == {"systemMessage"}
    assert "MARKERCONFLICT" in out["systemMessage"] and "MARKERUNVERIFIED" in out["systemMessage"]


def test_antigravity_gets_the_design_conflict_on_stderr(h):
    pass_with_conflict_notes(h)
    out, err = run_hook("antigravity", build_payload("antigravity", h.root))
    assert out == {} and "MARKERCONFLICT" in err
