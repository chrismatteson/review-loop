"""Command line: `review-loop <init|pin|review|resume|status|standards|hook|install|uninstall|reset>`."""

from __future__ import annotations

import argparse
import io
import json
import os
import sys
from pathlib import Path

from . import NAME, __version__, gitwork, hooks, install, loop, procs, progress, state
from .config import ConfigError, load_config
from .engines import EngineError
from .install import HOSTS
from .prompts import PromptError
from .standards import StandardsError, format_rules, resolve_standards
from .state import StateError

# EXIT_ERROR: a bad invocation or a failure to run (git, engine, state, I/O); nothing was decided.
EXIT_OK, EXIT_BLOCK, EXIT_ERROR, EXIT_ESCALATE = 0, 1, 2, 3

CONFIG_TEMPLATE = """\
# review-loop repo config. Every key is optional; defaults are shown commented out
# (`checks` is an example: there are none by default).
# [gate]
# checks = ["pytest -q"]        # commands that must pass before any judge runs
# require_commit = false
# [review]
# max_rounds = 8
# [reviewer]
# engine = "auto"                # auto | claude | codex | antigravity | custom
# [standards]
# packs = ["default"]
"""
CRITERIA_TEMPLATE = """\
# Definition of done

List the checkable criteria for this task, one per line. Judges grade the work against these.

- (replace this with your first criterion)
"""


def _require_repo_root(repo: str | None) -> Path:
    root = gitwork.find_repo_root(Path(repo or "."))
    if root is None:
        raise loop.TaskError("not inside a git repository")
    return root


def _init(root: Path, _: argparse.Namespace) -> int:
    directory = root / ".review-loop"
    directory.mkdir(exist_ok=True)
    for name, text in (("config.toml", CONFIG_TEMPLATE), ("CRITERIA.md", CRITERIA_TEMPLATE)):
        if (directory / name).exists():
            print(f"kept existing {directory / name}")
        else:
            (directory / name).write_text(text, encoding="utf-8")
            print(f"wrote {directory / name}")
    return EXIT_OK


def _pin(root: Path, args: argparse.Namespace) -> int:
    if args.amend:
        if not args.reason:
            raise loop.TaskError("--amend needs --reason")
        task = loop.amend_task(root, args.reason)
        changed = ", ".join(task["amendments"][-1]["changed"])
        print(f"amended {changed} ({len(task['amendments'])} amendment(s) logged)")
        if task["status"] == "escalated":
            print("the task is still escalated: run `review-loop resume` to restart the review")
    else:
        task = loop.pin_task(root, args.base, args.criteria)
        print(f"pinned task at {task['base'][:12]} with criteria {args.criteria}")
    return EXIT_OK


def _discard_stdout() -> None:
    # Point stdout at devnull so the flush at interpreter exit cannot fail again (Python docs, SIGPIPE).
    os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())


def _print_then_exit_with(code: int, lines: list[str]) -> int:
    """Print `lines` and return `code`, also when the reader has gone (`review-loop review | head -n 1`).

    For the commands whose exit code is a verdict: a closed pipe must not turn a block into a 0.
    """
    try:
        print("\n".join(lines), flush=True)
    except BrokenPipeError:
        _discard_stdout()
    return code


def _review(root: Path, args: argparse.Namespace) -> int:
    outcome = loop.run_review(root, args.host, manual=True)
    lines = [outcome.reason]
    if outcome.report_path:
        lines.append(f"report: {outcome.report_path}")
    if outcome.note:
        lines.append(outcome.note)
    # Allowed unreviewed (out of time, interrupted, lock busy) is not a pass, so it does not exit 0.
    codes = {
        loop.Kind.BLOCK: EXIT_BLOCK,
        loop.Kind.UNREVIEWED: EXIT_BLOCK,
        loop.Kind.ESCALATE: EXIT_ESCALATE,
    }
    return _print_then_exit_with(codes.get(outcome.kind, EXIT_OK), lines)


def _resume(root: Path, _: argparse.Namespace) -> int:
    task = loop.resume_task(root)
    print(f"resumed the escalated task: a fresh round window starts after round {task['round']}")
    return EXIT_OK


def _print_status(root: Path, _: argparse.Namespace) -> int:
    task = loop.describe_task(root)
    hooks_in = install.find_installed_hosts(root)
    hooks_user = install.find_installed_hosts(Path.home(), user=True)
    lines = [
        f"gate: {'active' if loop.is_gate_enabled(root) else 'inactive'}",
        f"hook installed (repo): {', '.join(hooks_in) if hooks_in else 'none'}",
        f"hook installed (user): {', '.join(hooks_user) if hooks_user else 'none'}",
        *progress.describe_progress(root),
    ]
    if task is None:
        return _print_then_exit_with(EXIT_BLOCK, [*lines, "no pinned task"])
    return _print_then_exit_with(EXIT_OK, [*lines, json.dumps(task, indent=2, sort_keys=True)])


def _print_standards(root: Path, args: argparse.Namespace) -> int:
    resolved = resolve_standards(load_config(root))
    if args.json:
        print(json.dumps([r.__dict__ | {"key": r.key} for r in resolved.rules], indent=2))
    else:
        print(format_rules(resolved.rules))
    for warning in resolved.warnings:
        print(f"warning: {warning}", file=sys.stderr)
    return EXIT_OK


def _reset(root: Path, _: argparse.Namespace) -> int:
    cleared = state.reset(root, gitwork.find_head_sha(root))
    print(
        "cleared task state (the reset is recorded in the ledger)"
        if cleared
        else "no state to clear"
    )
    return EXIT_OK


def _install(root: Path, args: argparse.Namespace) -> int:
    # `main` passes the home directory as `root` for --user.
    for line in install.install(args.host_name, root, user=args.user):
        print(line)
    return EXIT_OK


def _uninstall(root: Path, args: argparse.Namespace) -> int:
    for line in install.uninstall(args.host_name, root, user=args.user):
        print(line)
    return EXIT_OK


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog=NAME, description="A Stop-hook review gate for coding agents."
    )
    parser.add_argument("--version", action="version", version=f"{NAME} {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)
    repo = argparse.ArgumentParser(add_help=False)
    repo.add_argument("--repo", help="repository to act on (default: the current directory's)")

    sub.add_parser(
        "init", parents=[repo], help="create .review-loop/ with a config and a criteria template"
    )
    pin = sub.add_parser(
        "pin",
        parents=[repo],
        help="pin the criteria, repo config, user config, brief, standards packs and git filter setup, "
        "and start a task",
    )
    pin.add_argument("--base", help="base ref the work is measured from (default HEAD)")
    pin.add_argument(
        "--criteria", default=loop.DEFAULT_CRITERIA, help="criteria file, relative to the repo"
    )
    pin.add_argument(
        "--amend",
        action="store_true",
        help="accept edits to what is pinned (criteria, repo config, user config, brief, standards packs, "
        "git filter setup), logging the change; an escalated task stays escalated until `resume`",
    )
    pin.add_argument("--reason", help="why the criteria changed (required with --amend)")
    # In `review --help` too: on an advisory host the agent acts on the exit code alone.
    review_help = (
        "run the review now; exit 0 pass (or nothing to review), 1 block (including changes "
        "with no pinned task) or could not finish (interrupted, lock busy, deadline), "
        "2 usage or runtime error (nothing decided), 3 escalated (see `resume`)"
    )
    review = sub.add_parser("review", parents=[repo], help=review_help, description=review_help)
    review.add_argument(
        "--host",
        choices=HOSTS,
        default="claude",
        help="host the work is done in; picks the reviewer engine (a different one than the host, "
        "when installed), so name your own host",
    )
    sub.add_parser(
        "resume",
        parents=[repo],
        help="for the human: resume an escalated task with a fresh round window",
        description="For the human only: resume an escalated task with a fresh round window. The agent "
        "under review must not run this; `review-loop review` never resumes an escalated task.",
    )
    sub.add_parser("status", parents=[repo], help="show the pinned task and the judges' progress")
    standards = sub.add_parser("standards", parents=[repo], help="print the active rules")
    standards.add_argument("--json", action="store_true")
    sub.add_parser("reset", parents=[repo], help="clear the task state for this repo")
    hook = sub.add_parser("hook", help="Stop hook entry point (reads the host payload on stdin)")
    hook.add_argument("--host", choices=HOSTS, required=True)
    for name in ("install", "uninstall"):
        cmd = sub.add_parser(name, parents=[repo], help=f"{name} the Stop hook for a host")
        cmd.add_argument("host_name", metavar="host", choices=HOSTS)
        cmd.add_argument(
            "--user", action="store_true", help="user-level config instead of the repo's"
        )
    return parser


_COMMANDS = {
    "init": _init,
    "pin": _pin,
    "review": _review,
    "resume": _resume,
    "status": _print_status,
    "standards": _print_standards,
    "reset": _reset,
    "install": _install,
    "uninstall": _uninstall,
}


def main(argv: list[str] | None = None) -> int:
    """Run the CLI and return its exit code."""
    args = _build_parser().parse_args(argv)
    # A reason can name a file whose name is not UTF-8 (a surrogate escape): print it escaped.
    if isinstance(sys.stdout, io.TextIOWrapper):
        sys.stdout.reconfigure(errors="backslashreplace")
    if args.command == "hook":
        # Bytes, decoded leniently: a stray byte in the payload must not crash the hook before it starts.
        payload = sys.stdin.buffer.read().decode("utf-8", errors="replace")
        with procs.interrupt_on_signals():
            answer = hooks.handle_hook(args.host, payload)
        sys.stdout.write(answer + "\n")
        return EXIT_OK
    try:
        if args.command in ("install", "uninstall") and args.user:
            return _COMMANDS[args.command](Path.home(), args)  # user scope needs no repository
        if args.command == "review":
            with procs.interrupt_on_signals():
                code = _review(_require_repo_root(args.repo), args)
        else:
            code = _COMMANDS[args.command](_require_repo_root(args.repo), args)
        sys.stdout.flush()  # small output is only written here, so a closed pipe surfaces inside the try
        return code
    except BrokenPipeError:  # e.g. `review-loop standards | head -n 1`
        # Only the commands that always exit 0 get here: `review` and `status`, whose code is a verdict,
        # catch a closed pipe themselves (`_print_then_exit_with`) and keep their code.
        _discard_stdout()
        return EXIT_OK
    except (
        loop.TaskError,
        gitwork.GitError,
        gitwork.UnreadableFile,
        ConfigError,
        StandardsError,
        PromptError,
        EngineError,
        StateError,
        procs.Halted,  # a signal before or after `run_review`, which handles its own
        install.InstallError,
        OSError,  # after BrokenPipeError, which is one: e.g. a criteria path that is a directory
    ) as exc:
        print(f"review-loop: {exc}", file=sys.stderr)
        return EXIT_ERROR
