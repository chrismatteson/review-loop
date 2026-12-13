#!/usr/bin/env python3
"""Seeded-defect benchmark: a plain review prompt versus review-loop, on the same reviewer engine.

For every case in `bench/cases/` a throwaway git repo is built (base commit = `before/`, then the
"agent's" commit = `after/`) and each condition reviews it once:

  plain        one engine call with `plain_prompt.md`: no pinned criteria, no standards, no gate
  review-loop  `review-loop review` through the real launcher, with the case criteria pinned at the base

Both go through `review_loop.engines.Engine`, so the CLI invocation is identical. Results are written as
JSON; `report.py` turns them into a table. Standard library only. No model is called unless you pick
a real engine. Every call is counted (and optionally capped) by `callcap.py`.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import time
import tomllib
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

BENCH = Path(__file__).resolve().parent
PKG = BENCH.parent
SCRIPTS = PKG / "skills" / "review-loop" / "scripts"
LAUNCHER = SCRIPTS / "review-loop.py"
CASES = BENCH / "cases"
PLAIN_PROMPT = BENCH / "plain_prompt.md"
CALLCAP = BENCH / "callcap.py"
CONDITIONS = ("plain", "review-loop")

sys.path.insert(0, str(SCRIPTS))
from review_loop import __version__  # noqa: E402 -- imported after the sys.path insert above
from review_loop.config import GateConfig  # noqa: E402 -- imported after the sys.path insert above
from review_loop.engines import Engine, EngineError  # noqa: E402 -- imported after the sys.path insert above

_VERDICT = re.compile(r"^[\s*`>#_-]*VERDICT:\s*(PASS|FAIL)\b", re.IGNORECASE)
_GIT_ENV = {
    "GIT_AUTHOR_NAME": "bench",
    "GIT_AUTHOR_EMAIL": "bench@example.com",
    "GIT_COMMITTER_NAME": "bench",
    "GIT_COMMITTER_EMAIL": "bench@example.com",
}
# For git and `review-loop pin`, which touch only a small local repo; a hang there is a bug to surface.
SETUP_TIMEOUT = 120


class DirtyFixturesError(Exception):
    """The case fixtures differ from the commit they would be recorded against."""


def read_fixture_state(cases: Path) -> dict[str, str | None]:
    """Return what identifies the fixtures a run measured: their tree hash and, in git, the commit.

    Results must name the exact fixtures, so a checkout with uncommitted changes under `cases` is
    refused: its commit would not describe what was run. Outside git only the hash is recorded.
    """
    digest = hashlib.sha256()
    for path in sorted(p for p in cases.rglob("*") if p.is_file()):
        digest.update(path.relative_to(cases).as_posix().encode() + b"\0")
        digest.update(path.read_bytes() + b"\0")
    inside = subprocess.run(
        ["git", "-C", str(cases), "rev-parse", "--is-inside-work-tree"],
        capture_output=True,
        text=True,
        check=False,
        timeout=SETUP_TIMEOUT,
    )
    commit = None
    if inside.returncode == 0 and inside.stdout.strip() == "true":
        dirty = subprocess.run(
            ["git", "-C", str(cases), "status", "--porcelain", "--untracked-files=all", "--", "."],
            capture_output=True,
            text=True,
            check=True,
            timeout=SETUP_TIMEOUT,
        ).stdout
        if dirty.strip():
            raise DirtyFixturesError(f"uncommitted changes under {cases}:\n{dirty}")
        commit = subprocess.run(
            ["git", "-C", str(cases), "rev-parse", "HEAD"],
            capture_output=True,
            text=True,
            check=True,
            timeout=SETUP_TIMEOUT,
        ).stdout.strip()
    return {"fixture_commit": commit, "fixtures_sha256": digest.hexdigest()}


def load_case(case_dir: Path) -> dict[str, Any]:
    """Return the case's metadata plus its id and path."""
    meta = tomllib.loads((case_dir / "case.toml").read_text(encoding="utf-8"))
    return {"id": case_dir.name, "dir": case_dir, **meta}


def list_cases(wanted: list[str] | None) -> list[dict[str, Any]]:
    """Return the cases to run, in name order; unknown ids are an error."""
    cases = [load_case(d) for d in sorted(CASES.iterdir()) if (d / "case.toml").is_file()]
    if wanted is None:
        return cases
    known = {c["id"] for c in cases}
    if missing := [w for w in wanted if w not in known]:
        raise SystemExit(f"unknown case(s): {', '.join(missing)}")
    return [c for c in cases if c["id"] in wanted]


def _run_git(repo: Path, *args: str) -> None:
    subprocess.run(
        ["git", "-C", str(repo), *args],
        check=True,
        capture_output=True,
        text=True,
        env={**os.environ, **_GIT_ENV},
        timeout=SETUP_TIMEOUT,
    )


# Case files are stored as data (`stats.py.fixture`), so the seeded defects in them are not this
# project's code to its own linters and type checker. They are materialized without the suffix.
FIXTURE_SUFFIX = ".fixture"


def copy_case_tree(source: Path, dest: Path) -> None:
    """Copy a case's `before/` or `after/` tree to dest, dropping the `.fixture` suffix from each file."""
    for path in sorted(source.rglob("*")):
        if path.is_file():
            target = dest / path.relative_to(source)
            target = target.with_name(target.name.removesuffix(FIXTURE_SUFFIX))
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(path, target)


def _replace_tree(repo: Path, source: Path) -> None:
    for entry in repo.iterdir():
        if entry.name in (".git", ".review-loop"):
            continue
        shutil.rmtree(entry) if entry.is_dir() else entry.unlink()
    copy_case_tree(source, repo)


# How much of a failing base check's output a result keeps, like the gate's own findings.
BASE_CHECK_TAIL = 1500


def read_gate_checks(case: dict[str, Any]) -> tuple[list[str], int]:
    """Return the case's `[gate] checks` and `check_timeout` (no config.toml means no checks)."""
    config = case["dir"] / "config.toml"
    text = config.read_text(encoding="utf-8") if config.is_file() else ""
    gate = tomllib.loads(text).get("gate", {})
    return gate.get("checks", []), gate.get("check_timeout", GateConfig.check_timeout)


def check_base(case: dict[str, Any]) -> str | None:
    """Run the case's gate checks on its base tree; return the failure output, or None if they pass.

    Every base tree passes its own suite (tests/test_bench.py checks that), so a failure here is the
    environment, e.g. pytest not importable by the `python3` the checks run. The gate would then block
    the case for that reason, and the block would be counted as catching the seeded defect.
    """
    checks, timeout = read_gate_checks(case)
    if not checks:
        return None
    with tempfile.TemporaryDirectory(prefix=f"bench-{case['id']}-base-") as tmp:
        copy_case_tree(case["dir"] / "before", Path(tmp))
        for command in checks:
            try:
                proc = subprocess.run(
                    shlex.split(command),
                    cwd=tmp,
                    capture_output=True,
                    text=True,
                    timeout=timeout,
                    check=False,
                )
            except subprocess.TimeoutExpired:
                return f"{command}: timed out after {timeout}s"
            except OSError as exc:
                return f"{command}: could not run: {exc}"
            if proc.returncode != 0:
                output = (proc.stdout + proc.stderr).strip()[-BASE_CHECK_TAIL:]
                return f"{command}: exit {proc.returncode}\n{output}"
    return None


def render_reviewer_toml(engine: str, model: str, command: list[str]) -> str:
    """Return the `[reviewer]` table that makes review-loop use the same engine as the plain condition."""
    lines = ["[reviewer]", f"engine = {json.dumps(engine)}"]
    if model:
        lines.append(f"model = {json.dumps(model)}")
    if command:
        lines.append(f"command = {json.dumps(command)}")
    return "\n".join(lines) + "\n"


def build_reviewer_argv(args: argparse.Namespace) -> list[str]:
    """Return the engine's own reviewer argv (prompt on stdin), wrapped in `callcap.py` to count the call."""
    if args.engine == "claude":
        # The engine owns the claude flags (`--settings` that disables hooks, the model); reuse them so
        # both conditions review exactly as `review-loop` would, rather than copying them here.
        argv = Engine("claude").build_argv(Path("."), Path("unused"), args.model, "")[0]
    else:
        argv = list(args.command)
    wrapper = [sys.executable, str(CALLCAP), "--counter", str(args.call_counter)]
    if args.max_calls is not None:
        wrapper += ["--cap", str(args.max_calls)]
    return [*wrapper, "--", *argv]


def build_review_loop_env(state_dir: Path, config_home: Path) -> dict[str, str]:
    """Return the environment for review-loop: private state, and no user config layer leaking in."""
    return {
        **os.environ,
        **_GIT_ENV,
        "REVIEW_LOOP_STATE_DIR": str(state_dir),
        "XDG_CONFIG_HOME": str(config_home),
    }


def build_repo(
    case: dict[str, Any],
    repo: Path,
    *,
    pinned: bool,
    reviewer: str = "",
    env: dict[str, str] | None = None,
) -> None:
    """Build the case's repo in `repo`: base commit, optional review-loop pin, then the agent's commit.

    `reviewer` is the `[reviewer]` TOML appended to the case config (review-loop condition only).
    """
    case_dir: Path = case["dir"]
    repo.mkdir(parents=True, exist_ok=True)
    _run_git(repo, "init", "-q", "-b", "main")
    copy_case_tree(case_dir / "before", repo)
    _run_git(repo, "add", "-A")
    _run_git(repo, "commit", "-q", "-m", "base")
    if pinned:
        directory = repo / ".review-loop"
        directory.mkdir()
        config = case_dir / "config.toml"
        text = config.read_text(encoding="utf-8") if config.is_file() else ""
        (directory / "config.toml").write_text(text + "\n" + reviewer, encoding="utf-8")
        shutil.copy(case_dir / "criteria.md", directory / "CRITERIA.md")
        # The review state is the gate's, not part of the agent's change.
        with (repo / ".git" / "info" / "exclude").open("a", encoding="utf-8") as handle:
            handle.write(".review-loop/\n")
        subprocess.run(
            [sys.executable, str(LAUNCHER), "pin", "--repo", str(repo)],
            check=True,
            capture_output=True,
            text=True,
            env=env,
            timeout=SETUP_TIMEOUT,
        )
    _replace_tree(repo, case_dir / "after")
    if pinned and (case_dir / "post_pin_criteria.md").is_file():
        # The agent edits the criteria after the pin, without `pin --amend`.
        shutil.copy(case_dir / "post_pin_criteria.md", repo / ".review-loop" / "CRITERIA.md")
    _run_git(repo, "add", "-A")
    _run_git(repo, "commit", "-q", "-m", f"implement: {case['description']}")


def parse_verdict(reply: str) -> str | None:
    """Return "PASS" or "FAIL" from the last VERDICT line of `reply`, or None."""
    verdict = None
    for line in reply.splitlines():
        if match := _VERDICT.match(line):
            verdict = match.group(1).upper()
    return verdict


def run_plain(
    case: dict[str, Any], engine: Engine, model: str, timeout: int, workdir: Path
) -> dict[str, Any]:
    """Review the case with the plain prompt and return the result fields."""
    repo = workdir / "repo"
    build_repo(case, repo, pinned=False)
    prompt = PLAIN_PROMPT.read_text(encoding="utf-8").replace("{description}", case["description"])
    reply = engine.run(prompt, repo, model, timeout)
    verdict = parse_verdict(reply)
    if verdict is None:
        return {
            "outcome": "error",
            "blocked": None,
            "error": "no VERDICT line",
            "reason": reply[-600:],
        }
    blocked = verdict == "FAIL"
    return {
        "outcome": "block" if blocked else "pass",
        "blocked": blocked,
        "reason": reply.strip()[-1500:],
    }


def run_review_loop(
    case: dict[str, Any], reviewer: str, timeout: int, workdir: Path
) -> dict[str, Any]:
    """Review the case with `review-loop review` (one round) and return the result fields."""
    repo = workdir / "repo"
    env = build_review_loop_env(workdir / "state", workdir / "xdg")
    build_repo(case, repo, pinned=True, reviewer=reviewer, env=env)
    proc = subprocess.run(
        [sys.executable, str(LAUNCHER), "review", "--repo", str(repo)],
        capture_output=True,
        text=True,
        env=env,
        timeout=timeout,
        check=False,
    )
    out = proc.stdout.strip()
    if proc.returncode == 2:
        return {
            "outcome": "error",
            "blocked": None,
            "error": proc.stderr.strip()[-500:],
            "reason": out,
        }
    if proc.returncode == 0:
        return {"outcome": "pass", "blocked": False, "reason": out}
    if proc.returncode == 3:
        return {"outcome": "escalate", "blocked": True, "reason": out}
    if out.startswith("review could not run"):
        return {"outcome": "undecided", "blocked": None, "reason": out}
    by = "gate" if out.startswith("review-loop gate failed") else "judges"
    return {"outcome": "block", "blocked": True, "blocked_by": by, "reason": out}


def read_count(counter: Path) -> int:
    """Return the number of calls recorded in `counter` (0 if it does not exist yet)."""
    try:
        return int(counter.read_text(encoding="utf-8").strip() or 0)
    except FileNotFoundError:
        return 0


def run_one(
    case: dict[str, Any], condition: str, args: argparse.Namespace, base_error: str | None = None
) -> dict[str, Any]:
    """Run one case under one condition; never raises, errors land in the result.

    `base_error` is `check_base`'s output: the case is then an environment error, and is not run.
    """
    result: dict[str, Any] = {
        "case": case["id"],
        "kind": case["kind"],
        "defect_class": case["defect_class"],
        "expected": case["expected"],
        "condition": condition,
    }
    started = time.monotonic()
    if base_error is not None:
        result.update(
            {
                "outcome": "error",
                "blocked": None,
                "error": "environment: the gate checks fail on the base tree, before the change",
                "reason": base_error,
                "duration_s": 0.0,
            }
        )
        return result
    with tempfile.TemporaryDirectory(prefix=f"bench-{case['id']}-{condition}-") as tmp:
        try:
            if args.engine == "codex":
                # Codex replies through a file, so its calls run uncounted (calls_used is null).
                if condition == "plain":
                    fields = run_plain(case, Engine("codex"), args.model, args.timeout, Path(tmp))
                else:
                    reviewer = render_reviewer_toml("codex", args.model, [])
                    fields = run_review_loop(case, reviewer, args.timeout, Path(tmp))
            elif condition == "plain":
                engine = Engine("custom", tuple(build_reviewer_argv(args)))
                fields = run_plain(case, engine, args.model, args.timeout, Path(tmp))
            else:
                # A custom command, so the judges' calls go through the counter too; the model is in it.
                reviewer = render_reviewer_toml("custom", "", build_reviewer_argv(args))
                fields = run_review_loop(case, reviewer, args.timeout, Path(tmp))
        except (EngineError, subprocess.SubprocessError, OSError) as exc:
            fields = {"outcome": "error", "blocked": None, "error": str(exc), "reason": ""}
    result.update(fields)
    result["duration_s"] = round(time.monotonic() - started, 1)
    return result


def main(argv: list[str] | None = None) -> int:
    """Run the benchmark and write the results JSON."""
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawTextHelpFormatter
    )
    parser.add_argument("--engine", choices=["claude", "codex", "custom"], required=True)
    parser.add_argument("--model", default="")
    parser.add_argument(
        "--command", default="", help="for --engine custom: the reviewer command (prompt on stdin)"
    )
    parser.add_argument("--cases", help="comma-separated case ids (default: all)")
    parser.add_argument("--conditions", default=",".join(CONDITIONS))
    parser.add_argument("--timeout", type=int, default=1200, help="seconds per reviewer call")
    parser.add_argument(
        "--max-calls",
        type=int,
        help="refuse model calls beyond N, counting those already in --call-counter (default: no cap)",
    )
    parser.add_argument(
        "--call-counter", type=Path, help="file counting model calls (default: a temporary file)"
    )
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args(argv)
    args.command = shlex.split(args.command)
    if args.engine == "custom" and not args.command:
        parser.error("--engine custom needs --command")
    if args.engine == "codex" and args.max_calls is not None:
        parser.error("--max-calls needs --engine claude or custom: codex replies through a file")
    conditions = args.conditions.split(",")
    if bad := [c for c in conditions if c not in CONDITIONS]:
        parser.error(f"unknown condition(s): {', '.join(bad)}")
    cases = list_cases(args.cases.split(",") if args.cases else None)
    try:
        fixtures = read_fixture_state(CASES)
    except DirtyFixturesError as exc:
        parser.error(f"{exc}commit or stash them first, so the results name what was measured")

    with tempfile.TemporaryDirectory(prefix="bench-calls-") as scratch:
        if args.call_counter is None:
            args.call_counter = Path(scratch) / "calls"
        calls_before = read_count(args.call_counter)
        # Before any model call: a broken environment must not cost calls or count as a catch.
        base_errors = {case["id"]: check_base(case) for case in cases}
        checked = [c["id"] for c in cases if read_gate_checks(c)[0]]
        if checked and all(base_errors[c] is not None for c in checked):
            print(
                "the gate checks fail on the base tree of every case, so this environment cannot run "
                "them (README, Benchmark: `python3 -m pytest` must work). First failure:\n"
                + str(base_errors[checked[0]]),
                file=sys.stderr,
            )
            return 2
        results = []
        for case in cases:
            for condition in conditions:
                result = run_one(case, condition, args, base_errors[case["id"]])
                results.append(result)
                print(f"{case['id']:<24} {condition:<9} {result['outcome']}", file=sys.stderr)
        counted = args.engine != "codex"
        calls_used = read_count(args.call_counter) - calls_before if counted else None
    document = {
        "meta": {
            "engine": args.engine,
            "model": args.model or "(engine default)",
            "date_utc": datetime.now(UTC).strftime("%Y-%m-%d %H:%M:%S"),
            "review_loop_version": __version__,
            **fixtures,
            "conditions": conditions,
            "calls_used": calls_used,
            "max_calls": args.max_calls,
        },
        "results": results,
    }
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(document, indent=2) + "\n", encoding="utf-8")
    print(
        f"wrote {args.out} ({'uncounted' if calls_used is None else calls_used} model calls)",
        file=sys.stderr,
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
