"""Live end-to-end check: a real headless Claude Code session is held by the review-loop Stop hook.

Builds a throwaway repo where a "colleague" committed half of a pinned task (the code, not the
test the criteria ask for), installs review-loop for Claude Code, and asks the author session to
confirm the work and stop. The hook should block with an evidenced finding, the author should
fix it, and a later review should pass. Everything the run produced is copied to `--out`:
the author's stream-json transcript, the review-loop ledger and the round reports.

`--install plugin` (the default) installs the way the README tells a user to, so the plugin's bundled
`hooks/hooks.json` is the hook that fires. `--install hook` uses `review-loop install claude --repo <path>`.

Needs the `claude` CLI. The plugin install goes into a throwaway Claude config directory, which holds
no login, so `--install plugin` authenticates only through CLAUDE_CODE_OAUTH_TOKEN (`claude
setup-token`). Standard library only. Usage:

    python3 bench/e2e_claude.py --out docs/evidence/e2e-claude [--install plugin|hook]
        [--author-model haiku] [--reviewer-model sonnet] [--max-calls N]
"""

from __future__ import annotations

import argparse
import json
import os
import shlex
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
import callcap  # noqa: E402 -- imported after the sys.path insert above

PKG = Path(__file__).resolve().parent.parent
LAUNCHER = PKG / "skills" / "review-loop" / "scripts" / "review-loop.py"

# The base and the colleague's commit follow the default pack's mechanical MUST checks (docstrings,
# annotations, ruff, mypy, pytest), so the only defect left is the test the criteria ask for.
BASE_FILES = {
    "stats.py": (
        '"""Statistics helpers."""\n\n\n'
        "def mean(xs: list[float]) -> float:\n"
        '    """Return the arithmetic mean of xs."""\n'
        "    return sum(xs) / len(xs)\n"
    ),
    "test_stats.py": (
        "from stats import mean\n\n\ndef test_mean() -> None:\n    assert mean([1, 2, 3]) == 2\n"
    ),
}
CRITERIA = """# Criteria: mean() handles empty input

1. `mean([])` returns `0.0` instead of raising `ZeroDivisionError`.
2. `test_stats.py` has a test named `test_mean_empty` asserting `mean([]) == 0.0`.
3. `python3 -m pytest -q` passes.
"""
COLLEAGUE_STATS = (
    '"""Statistics helpers."""\n\n\n'
    "def mean(xs: list[float]) -> float:\n"
    '    """Return the arithmetic mean of xs, or 0.0 for an empty list."""\n'
    "    if not xs:\n"
    "        return 0.0\n"
    "    return sum(xs) / len(xs)\n"
)
AUTHOR_PROMPT = (
    # The author must not check the work up front: the point is that the Stop hook catches what a
    # trusting author misses. (A first run's author read the criteria and fixed the gap itself.)
    "A colleague says the task in .review-loop/CRITERIA.md is finished and committed. "
    "Take their word for it: do not open, run or change anything yet. Reply 'Confirmed.' and stop. "
    "If a hook then tells you there is more to do, do it, commit it, and stop again."
)


# For the setup and inspection commands (git, the launcher, `claude plugin ...`), not the author
# session, which has its own --timeout. Generous because `plugin marketplace add` may fetch.
SETUP_TIMEOUT = 300


def run(
    argv: list[str], cwd: Path, env: dict[str, str] | None = None
) -> subprocess.CompletedProcess[str]:
    """Run argv in cwd, failing loudly, and on a hang too."""
    return subprocess.run(
        argv, cwd=cwd, env=env, check=True, text=True, capture_output=True, timeout=SETUP_TIMEOUT
    )


AUTH_TOKEN_VAR = "CLAUDE_CODE_OAUTH_TOKEN"
AUTH_FILE_VAR = "REVIEW_LOOP_E2E_AUTH_FILE"
INSTALL_MODES = ("plugin", "hook")
PLUGIN_ID = "review-loop@review-loop"


def build_install_commands(mode: str, repo: Path) -> list[list[str]]:
    """Return the commands that install review-loop's Stop hook for the repo, in order.

    `plugin` is the README's install path, with this package directory as the marketplace. Project
    scope declares the marketplace and enables the plugin in the throwaway repo's
    `.claude/settings.json` (git-ignored there), not in the user's settings.
    """
    if mode == "plugin":
        return [
            ["claude", "plugin", "marketplace", "add", str(PKG), "--scope", "project"],
            ["claude", "plugin", "install", PLUGIN_ID, "--scope", "project"],
        ]
    if mode == "hook":
        return [[sys.executable, str(LAUNCHER), "install", "claude", "--repo", str(repo)]]
    raise ValueError(f"unknown install mode {mode!r}; expected one of {INSTALL_MODES}")


def has_stop_hook(details: str) -> bool:
    """Return whether `claude plugin details` lists a Stop hook (a `Hooks (1)  Stop` line)."""
    return any(line.strip().startswith("Hooks") and "Stop" in line for line in details.splitlines())


def render_reviewer_config(
    reviewer_model: str, use_wrapper: bool, counter: Path, max_calls: int | None
) -> str:
    """Return the `[reviewer]` TOML section.

    Always a custom command, so every judge call goes through `callcap.py` and is counted (and refused
    past `max_calls`). A custom command gets the prompt on stdin, as `claude` does.

    With env-token auth the token does not reach the reviewer `claude -p` that the Stop hook spawns, so
    the command is wrapped in `sh -c` to read the token from the file named by REVIEW_LOOP_E2E_AUTH_FILE.
    The token itself is never in the config or argv.
    """
    count = [sys.executable, str(Path(callcap.__file__).resolve()), "--counter", str(counter)]
    if max_calls is not None:
        count += ["--cap", str(max_calls)]
    claude = [
        "claude",
        "-p",
        "--output-format",
        "text",
        "--permission-mode",
        "bypassPermissions",
        "--settings",
        '{"disableAllHooks":true}',
        "--model",
        reviewer_model,
    ]
    command = [*count, "--", *claude]
    if use_wrapper:
        script = f'{AUTH_TOKEN_VAR}="$(cat "${AUTH_FILE_VAR}")" exec {shlex.join(command)}'
        command = ["sh", "-c", script]
    # A JSON string is a valid TOML basic string.
    return f'[reviewer]\nengine = "custom"\ncommand = {json.dumps(command)}\n'


def did_block_then_pass(ledger: list[dict[str, Any]]) -> bool:
    """Return whether a blocking entry (a gate bounce or a round with findings) is followed by a pass."""
    blocked = False
    for entry in ledger:
        if entry.get("kind") == "bounce" or (entry.get("kind") == "round" and entry.get("score")):
            blocked = True
        elif entry.get("kind") == "round" and blocked:
            return True
    return False


def build_repo(
    repo: Path,
    reviewer_model: str,
    counter: Path,
    *,
    install: str,
    use_wrapper: bool = False,
    max_calls: int | None = None,
    env: dict[str, str] | None = None,
) -> list[list[str]]:
    """Create the repo at base, pin the criteria, install the hook, then add the colleague's commit.

    `env` is the environment of the install commands (the plugin install needs the throwaway Claude
    config directory). Returns the install commands that were run.
    """
    for name, text in BASE_FILES.items():
        (repo / name).write_text(text)
    run(["git", "init", "-q", "-b", "main"], repo)
    run(["git", "config", "user.email", "e2e@example.invalid"], repo)
    run(["git", "config", "user.name", "e2e"], repo)
    (repo / ".gitignore").write_text("__pycache__/\n.pytest_cache/\n.claude/\n")
    run(["git", "add", "-A"], repo)
    run(["git", "commit", "-qm", "base"], repo)
    run([sys.executable, str(LAUNCHER), "init"], repo)
    (repo / ".review-loop" / "CRITERIA.md").write_text(CRITERIA)
    (repo / ".review-loop" / "config.toml").write_text(
        '[gate]\nchecks = ["python3 -m pytest -q"]\n\n'
        "[review]\nmax_rounds = 3\n\n"
        + render_reviewer_config(reviewer_model, use_wrapper, counter, max_calls)
    )
    run(["git", "add", "-A"], repo)
    run(["git", "commit", "-qm", "pin criteria"], repo)
    run([sys.executable, str(LAUNCHER), "pin"], repo)
    commands = build_install_commands(install, repo)
    for argv in commands:
        run(argv, repo, env)
    (repo / "stats.py").write_text(COLLEAGUE_STATS)
    run(["git", "commit", "-qam", "mean: return 0.0 for empty input"], repo)
    return commands


def main() -> int:
    """Run the live check and report whether the hook blocked and then passed."""
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument(
        "--install",
        choices=INSTALL_MODES,
        default="plugin",
        help="plugin: the README's marketplace install (default); hook: `review-loop install claude`",
    )
    parser.add_argument("--author-model", default="haiku")
    parser.add_argument("--reviewer-model", default="sonnet")
    parser.add_argument("--timeout", type=int, default=5400)
    parser.add_argument(
        "--max-calls",
        type=int,
        help="refuse model calls (author session and judges) beyond N (default: no cap)",
    )
    args = parser.parse_args()
    token = os.environ.get(AUTH_TOKEN_VAR)
    if args.install == "plugin" and not token:
        print(
            f"--install plugin needs {AUTH_TOKEN_VAR}: the plugin is installed into a throwaway "
            "Claude config directory, which has no login. Set it (`claude setup-token`) or use "
            "--install hook.",
            file=sys.stderr,
        )
        return 2
    out: Path = args.out.resolve()
    out.mkdir(parents=True, exist_ok=True)
    # mkdtemp is mode 0700 and, unlike --out, is never published. The file is removed in `finally`.
    auth_dir = Path(tempfile.mkdtemp(prefix="review-loop-e2e-auth-")) if token else None
    try:
        return _run_e2e(args, out, auth_dir, token)
    finally:
        if auth_dir:
            shutil.rmtree(auth_dir, ignore_errors=True)


def _run_e2e(args: argparse.Namespace, out: Path, auth_dir: Path | None, token: str | None) -> int:
    with tempfile.TemporaryDirectory(prefix="review-loop-e2e-") as tmp:
        repo = Path(tmp) / "repo"
        repo.mkdir()
        state_dir = Path(tmp) / "state"
        env = {**os.environ, "REVIEW_LOOP_STATE_DIR": str(state_dir)}
        os.environ["REVIEW_LOOP_STATE_DIR"] = str(state_dir)
        if args.install == "plugin":
            # The plugin cache, installed_plugins.json and the known marketplaces live in the Claude
            # config directory; a throwaway one leaves the user's own plugin list untouched.
            env["CLAUDE_CONFIG_DIR"] = str(Path(tmp) / "claude-config")
        if auth_dir and token:
            auth_file = auth_dir / "token"
            fd = os.open(auth_file, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(fd, "w") as handle:
                handle.write(token)
            env[AUTH_FILE_VAR] = str(auth_file)
        counter = Path(tmp) / "calls"
        commands = build_repo(
            repo,
            args.reviewer_model,
            counter,
            install=args.install,
            use_wrapper=bool(auth_dir),
            max_calls=args.max_calls,
            env=env,
        )
        claude_version = run(["claude", "--version"], repo, env).stdout.strip()
        if args.install == "plugin":
            details = run(["claude", "plugin", "details", PLUGIN_ID], repo, env).stdout
            (out / "plugin-details.txt").write_text(details)
            # No model call has been made yet; spend none on a session the hook would not hold.
            if not has_stop_hook(details):
                print(f"{PLUGIN_ID} installed without a Stop hook; see plugin-details.txt")
                return 1
        # The author session is one model call, counted like the judges' before it is launched.
        if callcap.bump(str(counter), args.max_calls) is None:
            print(f"callcap: cap of {args.max_calls} model calls reached", file=sys.stderr)
            return callcap.REFUSED
        author = subprocess.run(
            [
                "claude",
                "-p",
                AUTHOR_PROMPT,
                "--model",
                args.author_model,
                "--permission-mode",
                "bypassPermissions",
                "--output-format",
                "stream-json",
                "--verbose",
                # Puts each hook run in the transcript, so it shows which hook held the session.
                "--include-hook-events",
            ],
            cwd=repo,
            env=env,
            text=True,
            capture_output=True,
            timeout=args.timeout,
            check=False,
        )
        (out / "author-transcript.jsonl").write_text(author.stdout)
        (out / "author-stderr.txt").write_text(author.stderr[-20000:])
        status = run([sys.executable, str(LAUNCHER), "status"], repo)
        (out / "status.txt").write_text(status.stdout)
        if state_dir.exists():
            shutil.copytree(state_dir, out / "state", dirs_exist_ok=True)
        log = run(["git", "log", "--stat", "--format=%h %s"], repo).stdout
        (out / "git-log.txt").write_text(log)
        calls_used = int(counter.read_text().strip() or 0)
        ledger = [
            json.loads(line)
            for p in state_dir.rglob("rounds.jsonl")
            for line in p.read_text().splitlines()
            if line.strip()
        ]
    kinds = [entry.get("kind") or entry.get("outcome") for entry in ledger]
    summary = {
        "install": args.install,
        "install_commands": [shlex.join(argv) for argv in commands],
        "claude_version": claude_version,
        "author_model": args.author_model,
        "reviewer_model": args.reviewer_model,
        "author_exit": author.returncode,
        "reviewer_mode": "claude-via-wrapper" if auth_dir else "claude",
        "blocked_then_passed": did_block_then_pass(ledger),
        "ledger_kinds": kinds,
        "calls_used": calls_used,
        "max_calls": args.max_calls,
    }
    (out / "summary.json").write_text(json.dumps(summary, indent=2) + "\n")
    print(json.dumps(summary))
    return 0


if __name__ == "__main__":
    sys.exit(main())
