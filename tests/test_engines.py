"""Engine selection, the reviewer environment, the snapshot clone, and the subprocess runner."""

import ast
import json
import os
import re
import shlex
import shutil
import signal
import subprocess
import time
from pathlib import Path

import pytest
from review_loop import gitwork, loop, procs, prompts, state
from review_loop.config import ReviewerConfig
from review_loop.engines import API_KEY_VARS, Engine, EngineError, choose_engine, remove_api_keys

FAKES = Path(__file__).parent / "fakes"
PKG = Path(__file__).parents[1]
HOSTS_DOC = PKG / "docs" / "hosts.md"
CONFIG_DOC = PKG / "skills" / "review-loop" / "references" / "config.md"


@pytest.mark.parametrize(
    ("host", "installed", "expected"),
    [
        ("claude", ["claude", "codex", "agy"], "codex"),
        ("codex", ["claude", "codex", "agy"], "claude"),
        ("antigravity", ["claude", "codex", "agy"], "claude"),
        ("claude", ["claude", "agy"], "antigravity"),
        (
            "claude",
            ["claude"],
            "claude",
        ),  # falls back to the same engine: a fresh process is a fresh context
        ("codex", ["codex"], "codex"),
    ],
)
def test_auto_prefers_a_different_engine_than_the_host(only, host, installed, expected):
    only(*installed)
    assert choose_engine(ReviewerConfig(), host).name == expected


def test_no_engine_installed_is_an_error(only):
    only()
    with pytest.raises(EngineError, match="no reviewer engine available"):
        choose_engine(ReviewerConfig(), "claude")


def test_codex_is_unavailable_when_login_status_fails(only, monkeypatch):
    only("claude", "codex")
    monkeypatch.setenv("FAKE_CODEX_LOGIN_EXIT", "1")
    assert not Engine("codex").is_available()
    assert choose_engine(ReviewerConfig(), "claude").name == "claude"
    monkeypatch.setenv("FAKE_CODEX_LOGIN_EXIT", "0")
    assert Engine("codex").is_available()


def test_named_engine_must_be_available(only):
    only("claude")
    assert choose_engine(ReviewerConfig(engine="claude"), "codex").name == "claude"
    with pytest.raises(EngineError, match="codex is not available"):
        choose_engine(ReviewerConfig(engine="codex"), "claude")


def test_custom_command_engine_gets_the_prompt_on_stdin(h):
    h.write_config(f'[reviewer]\nengine = "custom"\ncommand = ["{FAKES / "engine.py"}"]\n')
    h.pin()
    h.reply(
        "correctness", "FINDING: x\nBreaks: b\nEvidence: file: src/app.py:1 -- bad\nVERDICT: FAIL\n"
    )
    outcome = h.review()
    assert outcome.kind == loop.BLOCK
    assert {c["engine"] for c in h.read_calls()} == {"engine.py"}


def test_custom_engine_without_a_command_is_an_error():
    with pytest.raises(EngineError, match="needs `command`"):
        choose_engine(ReviewerConfig(engine="custom"), "claude")


def test_reviewer_processes_get_the_recursion_guard_env(h):
    h.pin()
    h.review()
    assert {c["reviewer_env"] for c in h.read_calls()} == {"1"}
    assert "REVIEW_LOOP_REVIEWER" not in os.environ


def test_reviewer_processes_get_no_api_keys_and_keep_the_rest_of_the_env(h, monkeypatch):
    for name in API_KEY_VARS:
        monkeypatch.setenv(name, "sk-should-not-reach-the-reviewer")
    monkeypatch.setenv("SOME_UNRELATED_SETTING", "kept")
    h.pin()
    h.review()
    for call in h.read_calls():
        names = set(call["env_names"])
        assert names.isdisjoint(API_KEY_VARS) and "SOME_UNRELATED_SETTING" in names


def test_remove_api_keys_drops_only_the_listed_names():
    env = {name: "sk-x" for name in API_KEY_VARS} | {"PATH": "/bin", "MY_API_KEY_NOTE": "kept"}
    assert remove_api_keys(env) == {"PATH": "/bin", "MY_API_KEY_NOTE": "kept"}


def test_no_code_reads_an_api_key_variable():
    """Contract C31's check: no code reads a key from the environment; the list only removes keys."""
    skills = PKG / "skills"
    reads = [
        f"{path}:{number}: {line.strip()}"
        for path in sorted(skills.rglob("*"))
        if path.is_file() and "__pycache__" not in path.parts
        for number, line in enumerate(
            path.read_text(encoding="utf-8", errors="replace").splitlines(), 1
        )
        if re.search(r"(environ|getenv).*API_KEY", line)
    ]
    assert reads == []
    uses = [
        (path.name, node.lineno)
        for path in sorted(skills.rglob("*.py"))
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8")))
        if isinstance(node, ast.Name)
        and node.id == "API_KEY_VARS"
        and isinstance(node.ctx, ast.Load)
    ]
    # The only read of the list: the membership test in `remove_api_keys`.
    assert [name for name, _ in uses] == ["engines.py"], uses


def test_api_key_list_is_the_documented_one():
    assert set(API_KEY_VARS) == {
        "ANTHROPIC_API_KEY",
        "ANTHROPIC_AUTH_TOKEN",
        "OPENAI_API_KEY",
        "CODEX_API_KEY",
        "GEMINI_API_KEY",
        "GOOGLE_API_KEY",
    }
    for doc in (HOSTS_DOC, CONFIG_DOC):
        text = doc.read_text(encoding="utf-8")
        assert all(f"`{name}`" in text for name in API_KEY_VARS), doc


@pytest.mark.parametrize("doc", [HOSTS_DOC, CONFIG_DOC], ids=lambda p: p.name)
@pytest.mark.parametrize("engine", ["claude", "codex", "antigravity"])
def test_documented_reviewer_argv_is_the_one_built(doc, engine):
    argv, _ = Engine(engine).build_argv(Path("SNAPSHOT"), Path("REPLY_FILE"), "MODEL", "PROMPT")
    documented = [
        line
        for line in doc.read_text(encoding="utf-8").splitlines()
        if line.split()[:1] == [argv[0]]
    ]
    assert documented == [shlex.join(argv)], f"{doc.name} documents {documented} for {engine}"


def test_codex_reply_comes_from_its_output_file_and_flags(h):
    h.pin()
    h.reply(
        "correctness", "FINDING: x\nBreaks: b\nEvidence: command: p | output: o\nVERDICT: FAIL\n"
    )
    outcome = h.review(host="claude")  # claude host -> codex reviewer
    assert outcome.kind == loop.BLOCK
    argv = h.read_calls()[0]["argv"]
    assert h.read_calls()[0]["engine"] == "codex"
    assert (
        argv[:2] == ["exec", "-s"]
        and "--ephemeral" in argv
        and argv[argv.index("--disable") + 1] == "hooks"
    )
    assert argv[-1] == "-" and "-o" in argv


def test_claude_engine_flags_disable_hooks(h):
    h.pin()
    h.review(host="codex")
    argv = h.read_calls()[0]["argv"]
    assert h.read_calls()[0]["engine"] == "claude"
    assert argv[0] == "-p" and '{"disableAllHooks":true}' in argv and "bypassPermissions" in argv


def test_model_flag_is_passed_through(h):
    h.write_config('[reviewer]\nmodel = "m1"\n')
    h.pin()
    h.review(host="codex")
    argv = h.read_calls()[0]["argv"]
    assert argv[argv.index("--model") + 1] == "m1"


def test_antigravity_engine_gets_the_prompt_in_a_file_and_on_stdin(h, only):
    # Renamed from test_antigravity_engine_takes_the_prompt_as_an_argument: the prompt is no longer an
    # argv element, and 1500 new files make it far larger than one element may be.
    only("agy")
    for i in range(1500):
        h.write(f"gen/file_{i:04d}.txt", "x\n")
    h.pin()
    outcome = h.review(host="claude")
    assert outcome.kind == loop.PASS and {c["engine"] for c in h.read_calls()} == {"agy"}
    for call in h.read_calls():
        # The 1500 plus the task's own .review-loop files.
        total = re.search(r"(\d+) files changed in total", call["prompt"])
        assert total and int(total[1]) >= 1500
        assert max(len(a) for a in call["argv"]) < 4096


@pytest.mark.parametrize("engine", ["claude", "codex", "antigravity", "custom"])
def test_no_argv_element_carries_the_prompt(engine):
    prompt = "x" * (1 << 20)
    built = Engine(engine, ("mycmd", "--flag") if engine == "custom" else ())
    argv, stdin = built.build_argv(Path("SNAPSHOT"), Path("REPLY_FILE"), "MODEL", prompt)
    assert max(len(a) for a in argv) < 4096 and stdin == prompt


def test_judge_prompts_stay_bounded_and_state_the_file_count(h, only):
    only("claude")
    for i in range(5000):
        h.write(f"gen/file_{i:04d}.txt", "x\n")
    h.pin()
    h.review(host="codex")
    calls = h.read_calls()
    assert calls
    for call in calls:
        assert len(call["prompt"].encode()) < 64 * 1024, call["judge"]
        total = re.search(r"(\d+) files changed in total", call["prompt"])
        assert total and int(total[1]) >= 5000, call["judge"]


# --- snapshot ---


def checkout_snapshot_of(h):
    return gitwork.checkout_snapshot(
        h.root, h.tmp / "scratch", h.run_git("rev-parse", "HEAD").strip()
    )


def list_worktrees(h):
    return [
        line
        for line in h.run_git("worktree", "list", "--porcelain").splitlines()
        if line.startswith("worktree ")
    ]


def test_snapshot_has_uncommitted_untracked_and_deleted_state(h):
    h.write("src/app.py", "def run(x):\n    return 'edited'\n")  # modified, tracked
    (h.root / "tests/test_app.py").unlink()  # deleted
    h.write("src/new.py", "new = 1\n")  # untracked
    h.write(".gitignore", "ignored.txt\n")
    h.write("ignored.txt", "nope\n")
    with checkout_snapshot_of(h) as snap:
        assert "edited" in (snap / "src/app.py").read_text()
        assert not (snap / "tests/test_app.py").exists()
        assert (snap / "src/new.py").read_text() == "new = 1\n"
        assert not (snap / "ignored.txt").exists()
        assert len(list_worktrees(h)) == 1  # a clone, not a worktree of the user's repo
        kept = snap
    assert not kept.exists() and len(list_worktrees(h)) == 1
    # the real tree is untouched
    assert (h.root / "ignored.txt").exists() and not (h.root / "tests/test_app.py").exists()


def test_snapshot_applies_staged_renames(h):
    h.run_git("mv", "src/app.py", "src/renamed.py")
    with checkout_snapshot_of(h) as snap:
        assert (snap / "src/renamed.py").exists() and not (snap / "src/app.py").exists()


def test_snapshot_removed_when_the_body_raises(h):
    with pytest.raises(RuntimeError), checkout_snapshot_of(h) as snap:
        kept = snap
        raise RuntimeError("boom")
    assert not kept.exists() and len(list_worktrees(h)) == 1


def test_snapshot_removed_when_the_engine_fails(h, monkeypatch):
    h.pin()
    monkeypatch.setenv("FAKE_MODE", "crash")
    outcome = h.review()
    assert outcome.undecided
    assert not Path(h.read_calls()[0]["cwd"]).exists() and len(list_worktrees(h)) == 1


def test_snapshot_removed_when_the_engine_times_out(h, monkeypatch):
    h.write_config("[reviewer]\ntimeout = 1\n")
    h.pin()
    monkeypatch.setenv("FAKE_MODE", "hang")
    h.review()
    assert all(not Path(c["cwd"]).exists() for c in h.read_calls()) and len(list_worktrees(h)) == 1


def test_snapshot_reviews_a_type_change_as_a_deletion_and_an_addition(h):
    h.write("d/x.txt", "in a directory\n")
    h.write("f.txt", "a file\n")
    h.write("link.txt", "becomes a link\n")
    h.commit("shapes")
    h.run_git("rm", "-rq", "d")
    h.write("d", "now a file\n")
    (h.root / "f.txt").unlink()
    h.write("f.txt/inner.txt", "now a directory\n")
    (h.root / "link.txt").unlink()
    (h.root / "link.txt").symlink_to("src/app.py")
    with checkout_snapshot_of(h) as snap:
        assert (snap / "d").read_text() == "now a file\n"
        assert (snap / "f.txt/inner.txt").read_text() == "now a directory\n"
        assert (snap / "link.txt").is_symlink() and os.readlink(snap / "link.txt") == "src/app.py"


def test_snapshot_of_a_directory_replaced_by_a_symlink_and_back(h):
    h.write("d/x.txt", "in a directory\n")
    h.write("e/y.txt", "target\n")
    (h.root / "l").symlink_to("e")
    h.commit("shapes")
    shutil.rmtree(h.root / "d")
    (h.root / "d").symlink_to("e")
    (h.root / "l").unlink()
    h.write("l/z.txt", "a real directory now\n")
    with checkout_snapshot_of(h) as snap:
        assert (snap / "d").is_symlink() and (snap / "d/y.txt").read_text() == "target\n"
        assert not (snap / "l").is_symlink() and (snap / "l/z.txt").is_file()


def test_special_files_are_never_opened(h):
    # A FIFO blocks whoever opens it: listing, fingerprinting or copying one would hang the hook.
    base = h.run_git("rev-parse", "HEAD").strip()
    nested = h.root / "vendor/lib"
    nested.mkdir(parents=True)
    subprocess.run(["git", "-C", str(nested), "init", "-q"], check=True)
    (nested / "x.py").write_text("x = 1\n")
    os.mkfifo(nested / "q")
    os.mkfifo(h.root / "top-fifo")
    untracked = list(gitwork.iter_untracked_files(h.root))
    assert "vendor/lib/x.py" in untracked
    assert "vendor/lib/q" not in untracked and "top-fifo" not in untracked
    assert gitwork.fingerprint_changes(h.root, base)
    assert gitwork.read_working_file(h.root, "vendor/lib/q") is None
    assert gitwork.read_working_file(h.root, "vendor/lib/q", follow=True) is None
    with checkout_snapshot_of(h) as snap:
        assert (snap / "vendor/lib/x.py").is_file() and not (snap / "vendor/lib/q").exists()


def test_a_symlink_is_fingerprinted_by_its_target_not_followed(h):
    base = h.run_git("rev-parse", "HEAD").strip()
    (h.root / "dev").symlink_to("/dev/zero")  # reading through it would never end
    first = gitwork.fingerprint_changes(h.root, base)
    (h.root / "dev").unlink()
    (h.root / "dev").symlink_to("/dev/null")
    assert gitwork.fingerprint_changes(h.root, base) != first


def test_each_judge_reviews_its_own_snapshot(h, monkeypatch):
    # One judge's edits in its copy must not change what another judge sees.
    h.pin()
    monkeypatch.setenv("FAKE_WRITE_CORRECTNESS", "judge-scratch.txt")
    assert h.review().kind == loop.PASS
    calls = {c["judge"]: c for c in h.read_calls()}
    assert len({c["cwd"] for c in calls.values()}) == 3
    assert "judge-scratch.txt" in calls["correctness"]["files"]
    assert all("judge-scratch.txt" not in calls[j]["files"] for j in ("completeness", "craft"))
    assert not (h.root / "judge-scratch.txt").exists()
    assert all(not Path(c["cwd"]).exists() for c in calls.values())


def test_fingerprint_tracks_tracked_and_untracked_changes(h):
    base = h.run_git("rev-parse", "HEAD").strip()
    clean = gitwork.fingerprint_changes(h.root, base)
    assert gitwork.fingerprint_changes(h.root, base) == clean
    h.write("new.txt", "a")
    with_untracked = gitwork.fingerprint_changes(h.root, base)
    h.write("new.txt", "b")
    assert len({clean, with_untracked, gitwork.fingerprint_changes(h.root, base)}) == 3
    subprocess.run(["git", "-C", str(h.root), "checkout", "-q", "--", "."], check=True)


PAST = 1_000_000_000  # a fixed second long ago: nothing depends on the clock


def make_racily_clean_edit(h):
    """Edit src/app.py so its size and mtime still match the index, written in that same second."""
    h.run_git("config", "core.trustctime", "false")  # ctime cannot be set from a test
    path = h.root / "src/app.py"
    os.utime(path, (PAST, PAST))
    h.run_git("add", "src/app.py")
    h.run_git("update-index", "--refresh")
    os.utime(h.root / ".git/index", (PAST, PAST))
    path.write_text("def run(x):\n    return 7\n")  # same length as the committed text
    os.utime(path, (PAST, PAST))


def test_fingerprint_ignores_a_touch_after_a_racily_clean_edit(h):
    base = h.run_git("rev-parse", "HEAD").strip()
    make_racily_clean_edit(h)
    first = gitwork.fingerprint_changes(h.root, base)
    os.utime(h.root / "src/app.py", (PAST + 100,) * 2)
    assert gitwork.fingerprint_changes(h.root, base) == first


def test_a_touch_after_a_pass_does_not_trigger_a_re_review(h):
    h.pin()
    make_racily_clean_edit(h)
    assert h.review().kind == loop.PASS
    os.utime(h.root / "src/app.py", (PAST + 100,) * 2)
    calls = len(h.read_calls())
    assert h.review().kind == loop.PASS
    assert len(h.read_calls()) == calls


def test_the_diff_summary_shows_a_racily_clean_edit(h):
    base = h.run_git("rev-parse", "HEAD").strip()
    make_racily_clean_edit(h)
    assert "src/app.py | 2 +-" in prompts.summarize_diff(h.root, base, ["src/app.py"])


def test_fingerprint_leaves_the_users_index_untouched(h):
    base = h.run_git("rev-parse", "HEAD").strip()
    make_racily_clean_edit(h)
    index = h.root / ".git/index"
    before = (index.read_bytes(), index.stat().st_mtime_ns)
    gitwork.fingerprint_changes(h.root, base)
    assert (index.read_bytes(), index.stat().st_mtime_ns) == before


def test_fingerprint_covers_an_untracked_files_mode_and_kind(h):
    base = h.run_git("rev-parse", "HEAD").strip()
    path = h.write("tool.sh", "echo hi")
    plain = gitwork.fingerprint_changes(h.root, base)
    path.chmod(0o755)
    executable = gitwork.fingerprint_changes(h.root, base)
    assert executable != plain
    path.unlink()
    path.symlink_to("echo hi")  # a link whose target is the file's former text
    assert gitwork.fingerprint_changes(h.root, base) not in (plain, executable)


@pytest.mark.parametrize("engine", ["auto", "claude", "codex"])
def test_command_wins_over_every_engine_setting(engine):
    chosen = choose_engine(ReviewerConfig(engine=engine, command=["my-reviewer", "-x"]), "claude")
    assert chosen.name == "custom" and chosen.command == ("my-reviewer", "-x")


def test_command_alone_runs_the_custom_engine_end_to_end(h):
    h.write_config(f'[reviewer]\ncommand = ["{FAKES / "engine.py"}"]\n')
    h.pin()
    h.reply(
        "correctness", "FINDING: x\nBreaks: b\nEvidence: file: src/app.py:1 -- bad\nVERDICT: FAIL\n"
    )
    assert h.review().kind == loop.BLOCK
    assert {c["engine"] for c in h.read_calls()} == {"engine.py"}


def _make_failing_engine(tmp_path, stdout="", stderr=""):
    script = tmp_path / "failing-engine"
    script.write_text(
        "#!/usr/bin/env python3\nimport sys\n"
        f"sys.stdout.write({stdout!r})\nsys.stderr.write({stderr!r})\nsys.exit(1)\n"
    )
    script.chmod(0o755)
    return Engine("custom", (str(script),))


def test_exit_error_falls_back_to_stdout_and_hints_at_login(tmp_path, monkeypatch):
    # The claude CLI prints this on stdout, exits 1 and leaves stderr empty.
    monkeypatch.setenv("CLAUDE_CODE_OAUTH_TOKEN", "sekrit-token-value")
    engine = _make_failing_engine(tmp_path, stdout="Not logged in · Please run /login\n")
    with pytest.raises(EngineError) as raised:
        engine.run("prompt", tmp_path, timeout=30)
    message = str(raised.value)
    assert "exited 1: Not logged in" in message
    assert "[reviewer] command" in message and "CLAUDE_CODE_OAUTH_TOKEN" in message
    assert "sekrit-token-value" not in message


def test_exit_error_prefers_stderr_and_has_no_hint_otherwise(tmp_path):
    engine = _make_failing_engine(tmp_path, stdout="ignored", stderr="boom\n")
    with pytest.raises(EngineError) as raised:
        engine.run("prompt", tmp_path, timeout=30)
    assert str(raised.value) == "custom: exited 1: boom"


def test_snapshot_without_the_pinned_base_is_a_git_error(h):
    with pytest.raises(gitwork.GitError, match="not in the snapshot"):
        with gitwork.checkout_snapshot(h.root, h.tmp / "scratch", "0" * 40):
            pass
    assert not (h.tmp / "scratch" / "work").exists()


def test_git_failures_are_git_errors(h):
    # Not CalledProcessError: the hook allows a stop on GitError and crashes on anything unexpected.
    with pytest.raises(gitwork.GitError):
        gitwork.fingerprint_changes(h.root, "0" * 40)
    with pytest.raises(gitwork.GitError, match="timed out"):
        gitwork.run_git(h.root, "-c", "alias.wait=!sleep 5", "wait", timeout=0.5)


# --- the subprocess runner ---


def is_alive(pid):
    shown = subprocess.run(["ps", "-o", "stat=", "-p", str(pid)], capture_output=True, text=True)
    # A zombie has exited: it only waits for a parent (often init, here) to collect its status.
    return shown.returncode == 0 and not shown.stdout.strip().startswith("Z")


def assert_all_dead(pids):
    give_up = time.monotonic() + 10
    while any(is_alive(p) for p in pids) and time.monotonic() < give_up:
        time.sleep(0.1)
    assert [p for p in pids if is_alive(p)] == []


def read_spawned_pids(path):
    """The pids the `spawn` fake wrote: each engine and the grandchild it started."""
    return [int(p) for line in path.read_text().splitlines() for p in line.split()]


@pytest.fixture
def spawn(tmp_path, monkeypatch):
    path = tmp_path / "pids"
    monkeypatch.setenv("FAKE_MODE", "spawn")
    monkeypatch.setenv("FAKE_PIDS", str(path))
    return path


def test_timeout_kills_the_engine_and_its_grandchild(tmp_path, spawn):
    started = time.monotonic()
    with pytest.raises(EngineError, match="timed out after 1s"):
        Engine("claude").run("prompt", tmp_path, timeout=1)
    assert time.monotonic() - started < 1 + procs.GRACE + 2
    assert len(read_spawned_pids(spawn)) == 2
    assert_all_dead(read_spawned_pids(spawn))


def test_deadline_kills_the_engine_and_its_grandchild(tmp_path, spawn):
    started = time.monotonic()
    with pytest.raises(procs.DeadlineExceeded), procs.enforce_deadline(1):
        Engine("claude").run("prompt", tmp_path, timeout=600)
    assert time.monotonic() - started < 1 + procs.GRACE + 2
    assert_all_dead(read_spawned_pids(spawn))


def test_no_new_process_starts_after_the_deadline(tmp_path):
    with pytest.raises(procs.DeadlineExceeded), procs.enforce_deadline(0):
        procs.run_process(["touch", str(tmp_path / "ran")], cwd=tmp_path, timeout=10)
    assert not (tmp_path / "ran").exists()


def test_a_background_job_left_by_a_finished_command_is_killed(tmp_path):
    pid_file = tmp_path / "pid"
    script = f"sleep 600 > /dev/null 2>&1 & echo $! > {pid_file}"
    done = procs.run_process(["sh", "-c", script], cwd=tmp_path, timeout=10)
    assert done.returncode == 0
    assert_all_dead([int(pid_file.read_text())])


def test_the_runner_records_what_it_starts_and_forgets_what_ended(tmp_path):
    record = tmp_path / "processes"
    with procs.record_processes(record):
        procs.run_process(["true"], cwd=tmp_path, timeout=10)
    lines = [json.loads(line) for line in record.read_text().splitlines()]
    assert [line.get("argv") for line in lines] == [["true"], None]
    assert [("ended" in line) for line in lines] == [False, True]
    assert lines[0]["pgid"] == lines[1]["pgid"]
    assert procs._groups == set()


def wait_for_exit(proc, seconds=30):
    give_up = time.monotonic() + seconds
    while proc.poll() is None:
        assert time.monotonic() < give_up, "timed out waiting"
        time.sleep(0.05)


def kills_and_processes(kills):
    """What a failed leave-alone test saw: the signals this process sent, and every process `ps` lists."""
    shown = subprocess.run(
        ["ps", "-A", "-o", "pid,pgid,stat,etimes,args"], capture_output=True, text=True
    )
    return f"signals sent: {kills}\n{shown.stdout}"


@pytest.fixture
def kills(monkeypatch):
    """Log every signal this process sends (they still go out), to tell who killed a process left alone."""
    sent = []
    real_kill, real_killpg = os.kill, os.killpg

    def kill(pid, signum):
        sent.append(("kill", pid, signum))
        real_kill(pid, signum)

    def killpg(pgid, signum):
        sent.append(("killpg", pgid, signum))
        real_killpg(pgid, signum)

    monkeypatch.setattr(os, "kill", kill)
    monkeypatch.setattr(os, "killpg", killpg)
    return sent


def start_recorded_sleeper():
    """Start a `sleep` in a session of its own and record it, as the runner would; return its Popen."""
    sleeper = subprocess.Popen(["sleep", "600"], start_new_session=True)
    procs._register(sleeper.pid, ["sleep", "600"])
    return sleeper


ODD_ARGVS = {
    "newline": ["sleep", "600\n"],
    "tab": ["sleep", "600\t"],
    "trailing-space": ["sleep", "600 "],
    "empty-last-argument": ["sh", "-c", "sleep 600", ""],
    "non-ascii": ["sh", "-c", "sleep 600", "josé 日本"],
    "exec": ["sh", "-c", "exec sleep 600"],
}


@pytest.mark.parametrize("argv", ODD_ARGVS.values(), ids=ODD_ARGVS)
@pytest.mark.parametrize("locale", ["C", "C.UTF-8"])
def test_kill_recorded_kills_a_leader_whatever_its_argv_looks_like(
    tmp_path, monkeypatch, locale, argv
):
    # `ps` cannot show these faithfully, so the reaper must not depend on what it shows.
    monkeypatch.setenv("LC_ALL", locale)
    record = tmp_path / "processes"
    leader = None
    try:
        with procs.record_processes(record):
            leader = subprocess.Popen(argv, start_new_session=True)
            procs._register(leader.pid, argv)
        assert procs.kill_recorded(record) == []
        wait_for_exit(leader, 10)
    finally:
        if leader is not None:
            procs._signal_group(leader.pid, signal.SIGKILL)
            leader.wait()


def test_kill_recorded_leaves_a_process_that_started_after_its_record_line(tmp_path, kills):
    # An id reused by a newer process: the line is older than the process, so it is not ours.
    record = tmp_path / "processes"
    stranger = subprocess.Popen(["sleep", "600"], start_new_session=True)
    try:
        line = {"pgid": stranger.pid, "at": time.time() - 60, "argv": ["sleep", "600"]}
        record.write_text(json.dumps(line) + "\n", encoding="utf-8")
        assert procs.kill_recorded(record) == []
        with pytest.raises(subprocess.TimeoutExpired):
            stranger.wait(timeout=2)
            # Only reached when the process exited, i.e. kill_recorded wrongly killed it: raises must not
            # then be satisfied, so the failure has to be raised inside the block.
            pytest.fail(
                f"{stranger.pid} exited {stranger.returncode}; {kills_and_processes(kills)}"
            )
    finally:
        procs._signal_group(stranger.pid, signal.SIGKILL)
        stranger.wait()


def test_kill_recorded_reports_a_line_whose_time_it_cannot_use(tmp_path):
    record = tmp_path / "processes"
    old = subprocess.Popen(["sleep", "600"], start_new_session=True)
    future = subprocess.Popen(["sleep", "600"], start_new_session=True)
    try:
        lines = [
            {"pgid": old.pid, "argv": ["sleep", "600"]},
            {"pgid": future.pid, "at": time.time() + 3600, "argv": ["sleep", "600"]},
        ]
        record.write_text("".join(json.dumps(x) + "\n" for x in lines), encoding="utf-8")
        left = procs.kill_recorded(record)
        assert [entry.split()[0] for entry in left] == [str(old.pid), str(future.pid)]
        for proc in (old, future):
            with pytest.raises(subprocess.TimeoutExpired):
                proc.wait(timeout=1)
    finally:
        for proc in (old, future):
            procs._signal_group(proc.pid, signal.SIGKILL)
            proc.wait()


def write_record(path, *entries):
    path.write_text("".join(json.dumps(entry) + "\n" for entry in entries), encoding="utf-8")


def start_leaderless_group(record, delay):
    """Start a group whose leader has exited, `delay` seconds after its record line; return (pgid, member).

    The record gets the start line of the group, as the runner would write it, and nothing else.
    """
    script = f"sleep {delay}; sleep 600 >/dev/null 2>&1 & echo $!"
    leader = subprocess.Popen(
        ["sh", "-c", script], stdout=subprocess.PIPE, text=True, start_new_session=True
    )
    write_record(record, {"pgid": leader.pid, "at": time.time(), "argv": ["sh", "-c", script]})
    assert leader.stdout is not None
    member = int(leader.stdout.readline())
    leader.stdout.close()
    leader.wait()
    return leader.pid, member


@pytest.mark.parametrize("delay", [0, 3])
def test_kill_recorded_kills_a_group_whose_leader_has_exited(tmp_path, delay):
    record = tmp_path / "processes"
    pgid, member = start_leaderless_group(record, delay)
    try:
        assert procs.kill_recorded(record, alive_until=time.time()) == []
        assert_all_dead([member])
    finally:
        procs._signal_group(pgid, signal.SIGKILL)


@pytest.mark.parametrize("delay", [0, 3])
def test_kill_recorded_kills_a_leaderless_group_by_the_records_mtime(tmp_path, delay):
    record = tmp_path / "processes"
    pgid, member = start_leaderless_group(record, delay)
    try:
        os.utime(record)  # the heartbeat, after the member started
        assert procs.kill_recorded(record) == []
        assert_all_dead([member])
    finally:
        procs._signal_group(pgid, signal.SIGKILL)


def test_kill_recorded_leaves_a_leaderless_group_whose_record_is_older_than_its_members(
    tmp_path, kills
):
    # An unrelated group that took over the id after the review died: it started long after the last sign
    # of life.
    record = tmp_path / "processes"
    pgid, member = start_leaderless_group(record, 0)
    try:
        long_ago = time.time() - 30
        os.utime(record, (long_ago, long_ago))
        assert procs.kill_recorded(record) == []
        assert is_alive(member), f"member {member}; {kills_and_processes(kills)}"
    finally:
        procs._signal_group(pgid, signal.SIGKILL)


def test_kill_recorded_leaves_a_group_ps_shows_with_a_wrapped_elapsed_time(tmp_path, monkeypatch):
    # procps prints this for a process that started after it read the uptime: a negative difference,
    # wrapped. Seen for a member started a moment before the sweep, which then killed it.
    listing = b"  4242  4241 47721-21:56:48\n  4243  4243       00:05\n"
    monkeypatch.setattr(
        procs,
        "run_process",
        lambda argv, **_kw: subprocess.CompletedProcess(list(argv), 0, listing, b""),
    )
    assert procs._list_groups() == {4241: {4242: 0}, 4243: {4243: 5}}
    record = tmp_path / "processes"
    now = time.time()
    write_record(record, {"pgid": 4241, "at": now, "argv": ["sh"]})
    signalled = []
    monkeypatch.setattr(procs, "_signal_group", lambda pgid, signum: signalled.append(pgid))
    assert procs.kill_recorded(record, alive_until=now - 30) == []
    assert signalled == []


def test_kill_recorded_leaves_a_group_whose_end_line_was_written(tmp_path):
    record = tmp_path / "processes"
    pgid, member = start_leaderless_group(record, 0)
    leader = start_recorded_sleeper()  # a second group, with its leader still running
    try:
        lines = [json.loads(line) for line in record.read_text().splitlines()]
        write_record(
            record,
            *lines,
            {"pgid": pgid, "ended": time.time()},
            {"pgid": leader.pid, "at": time.time(), "argv": ["sleep", "600"]},
            {"pgid": leader.pid, "ended": time.time()},
        )
        assert procs.kill_recorded(record, alive_until=time.time()) == []
        assert is_alive(member) and leader.poll() is None
    finally:
        procs._signal_group(pgid, signal.SIGKILL)
        procs._signal_group(leader.pid, signal.SIGKILL)
        leader.wait()
        procs._groups.discard(leader.pid)


def test_kill_recorded_kills_a_group_that_was_ended_and_started_again(tmp_path):
    record = tmp_path / "processes"
    pgid, member = start_leaderless_group(record, 0)
    try:
        lines = [json.loads(line) for line in record.read_text().splitlines()]
        write_record(record, {"pgid": pgid, "ended": time.time()}, *lines)
        assert procs.kill_recorded(record, alive_until=time.time()) == []
        assert_all_dead([member])
    finally:
        procs._signal_group(pgid, signal.SIGKILL)


@pytest.mark.parametrize(
    "pgid", [0, 1, -5, "77", True, None, 1.0], ids=["0", "1", "-5", "str", "true", "none", "float"]
)
def test_kill_recorded_ignores_a_line_without_a_usable_group_id(tmp_path, monkeypatch, pgid):
    record = tmp_path / "processes"
    now = time.time()
    record.write_text(
        "\n".join(
            [
                json.dumps({"pgid": pgid, "at": now - 5, "argv": ["x"]}),
                json.dumps([0, 1, 77]),
                json.dumps("77"),
                json.dumps(7),
                "null",
                "{}",
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    # A listing that would justify killing any of those ids, if one were taken for a group id.
    everything = {0: {5: 999}, 1: {1: 999}, -5: {6: 999}, 77: {7: 999}}
    monkeypatch.setattr(procs, "_list_groups", lambda: everything)
    signalled = []
    monkeypatch.setattr(procs, "_signal_group", lambda pgid, signum: signalled.append(pgid))
    assert procs.kill_recorded(record, alive_until=now) == []
    assert signalled == []


def test_the_reaper_kills_what_is_recorded_when_the_review_ends_with_an_exception(tmp_path):
    # The real ordering (`loop._lock_and_make_scratch`): the directory holding the record is removed as
    # soon as the block is left, before a reaper that had to read the record could get to it.
    scratch = tmp_path / "scratch"
    scratch.mkdir()
    sleeper = None
    try:
        with pytest.raises(RuntimeError):
            try:
                with procs.record_processes(scratch / "processes"):
                    sleeper = start_recorded_sleeper()
                    raise RuntimeError("a judge thread may still be running")
            finally:
                shutil.rmtree(scratch)
        wait_for_exit(sleeper)
    finally:
        if sleeper is not None:
            sleeper.kill()
            sleeper.wait()
            procs._groups.discard(sleeper.pid)


def test_the_reaper_kills_nothing_after_a_normal_finish(tmp_path):
    # A normal finish has waited for its children, so the reaper is told so and exits at once; this
    # sleeper stands in for a group it would wrongly kill if it reaped anyway.
    record = tmp_path / "processes"
    sleeper = None
    try:
        with procs.record_processes(record):
            sleeper = start_recorded_sleeper()
        reapers = []
        give_up = time.monotonic() + 30
        while True:
            reapers = subprocess.run(
                ["pgrep", "-f", f"reap_when_closed.* {record}$"], capture_output=True, text=True
            ).stdout.split()
            if not reapers:
                break
            assert time.monotonic() < give_up, "reaper did not exit"
            time.sleep(0.05)
        assert sleeper.poll() is None
    finally:
        if sleeper is not None:
            sleeper.kill()
            sleeper.wait()
            procs._groups.discard(sleeper.pid)


def test_a_reaper_that_cannot_check_leaves_the_record_for_the_next_review(
    tmp_path, monkeypatch, capsys
):
    # Pins existing behaviour: it may pass on code from before the reaper's print was removed. The reaper has
    # nowhere to report (stderr is DEVNULL), so what matters is that it leaves the record to the next sweep.
    pgrep = shutil.which("pgrep")
    assert pgrep
    no_ps = tmp_path / "bin"
    no_ps.mkdir()  # empty: the reaper runs by absolute interpreter path, and `ps` is not found
    monkeypatch.setenv("PATH", str(no_ps))
    snapshots = tmp_path / "snapshots"
    record = snapshots / "1-abcd" / "processes"
    record.parent.mkdir(parents=True)
    monkeypatch.setattr(state, "locate_snapshots_dir", lambda root: snapshots)

    write_end = procs._start_reaper(record)
    pgid = 4000001  # unused: the reaper must fail at `ps`, before it looks at the group
    line = json.dumps({"pgid": pgid, "argv": ["sleep", "600"]}) + "\n"
    record.write_text(line, encoding="utf-8")
    os.close(write_end)  # no finished byte: the review was SIGKILLed

    give_up = time.monotonic() + 30
    while subprocess.run(
        [pgrep, "-f", f"reap_when_closed.* {record}$"], capture_output=True, text=True
    ).stdout.split():
        assert time.monotonic() < give_up, "reaper did not exit"
        time.sleep(0.05)
    assert record.read_text(encoding="utf-8") == line

    loop._sweep_stale_scratch(tmp_path)
    assert str(pgid) in capsys.readouterr().err


SOURCES = Path(__file__).parents[1] / "skills/review-loop/scripts/review_loop"


def test_every_subprocess_goes_through_the_runner():
    # One runner owns process groups, timeouts and the deadline; a direct call would escape all three.
    starters = {"run", "Popen", "call", "check_call", "check_output", "system", "popen", "spawnv"}
    direct = []
    for path in sorted(SOURCES.glob("*.py")):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.ImportFrom) and node.module == "subprocess":
                direct.append(f"{path.name} from subprocess import")
            if (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and isinstance(node.func.value, ast.Name)
                and node.func.value.id in ("subprocess", "os")
                and node.func.attr in starters
            ):
                direct.append(f"{path.name} {node.func.value.id}.{node.func.attr}")
    assert direct == ["procs.py subprocess.Popen"]


# The helper owns the decode policy; these sites read text on purpose with their own, named here.
_LENIENT_READERS = {"gate.py": "_read_file"}


def _list_text_reads(tree: ast.AST, owner: str = "") -> list[tuple[str, int, str]]:
    """Return (enclosing function, line, call) for each `.read_text()` and each `.open()` that reads text."""
    found = []
    for node in ast.iter_child_nodes(tree):
        if isinstance(node, ast.FunctionDef):
            found += _list_text_reads(node, node.name)
            continue
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
            modes = [a.value for a in node.args if isinstance(a, ast.Constant)]
            modes += [k.value.value for k in node.keywords if isinstance(k.value, ast.Constant)]
            text_open = (
                node.func.attr == "open"
                and not (isinstance(node.func.value, ast.Name) and node.func.value.id == "os")
                and not any(isinstance(m, str) and set(m) & set("abwx+") for m in modes)
            )
            if node.func.attr == "read_text" or text_open:
                found.append((owner, node.lineno, node.func.attr))
        found += _list_text_reads(node, owner)
    return found


def test_every_text_read_goes_through_the_helper():
    # A bare `read_text` raises UnicodeDecodeError, which each caller used to catch (or not) alone.
    direct = []
    for path in sorted(SOURCES.glob("*.py")):
        for owner, line, call in _list_text_reads(ast.parse(path.read_text(encoding="utf-8"))):
            if path.name == "textio.py" or _LENIENT_READERS.get(path.name) == owner:
                continue
            direct.append(f"{path.name}:{line} {call}")
    assert direct == []


def test_codex_reply_with_a_bad_byte_is_text_not_an_exception(tmp_path, monkeypatch):
    bin_dir = tmp_path / "fakebin"
    bin_dir.mkdir()
    fake = bin_dir / "codex"
    fake.write_text(
        "#!/usr/bin/env python3\nimport sys\nfrom pathlib import Path\n"
        "Path(sys.argv[sys.argv.index('-o') + 1]).write_bytes(b'VERDICT: PASS \\xff\\n')\n"
    )
    fake.chmod(0o755)
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ['PATH']}")
    reply = Engine("codex").run("prompt", tmp_path, timeout=30)
    assert reply.startswith("VERDICT: PASS") and "\ufffd" in reply
