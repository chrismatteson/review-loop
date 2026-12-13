"""Run the mechanical MUST checks of the default standards pack on a source tree.

The commands come from the pack itself, so a new or reworded rule changes what is run. A rule whose
command this module does not know how to run fails loudly instead of being skipped.
"""

from __future__ import annotations

import os
import re
import shlex
import shutil
import subprocess
import sys
import tomllib
from collections.abc import Callable
from pathlib import Path

PACK = (
    Path(__file__).parents[1]
    / "skills"
    / "review-loop"
    / "references"
    / "standards"
    / "default.toml"
)
RUNNABLE_TOOLS = {"ruff", "mypy", "python", "pytest", "git", "grep", "ls", "shellcheck"}
BIN = Path(sys.executable).parent
# Test files, as the pack's PY-001 and PY-014 name them.
TEST_FILE_REGEX = r"(^|/)(test_[^/]*\.py|[^/]*_test\.py|conftest\.py)$|(^|/)tests/"


def list_pack_commands() -> dict[str, str]:
    """Return {rule id: command} for every MUST rule whose `check` starts with a runnable command.

    The command is the backticked span when the check starts with a backtick, otherwise the text up
    to the first `;` or the first sentence end (a full stop after a word that ends the text or precedes a
    capital).
    """
    rules = tomllib.loads(PACK.read_text(encoding="utf-8"))["rule"]
    commands = {}
    for rule in rules:
        if rule["level"] != "MUST":
            continue
        check = rule["check"].strip()
        if check.startswith("`"):
            command = check[1:].split("`", 1)[0]
        else:
            command = re.split(r";|(?<=\S)\.(?:\s+[A-Z]|$)", check, maxsplit=1)[0]
        if command.split()[:1] and command.split()[0] in RUNNABLE_TOOLS:
            commands[rule["id"]] = command.strip()
    return commands


def _run(command: str, tree: Path) -> subprocess.CompletedProcess[str]:
    env = {
        **os.environ,
        "PATH": f"{BIN}{os.pathsep}{os.environ['PATH']}",
        "RUFF_NO_CACHE": "true",
        "MYPY_CACHE_DIR": os.devnull,
        "PYTHONDONTWRITEBYTECODE": "1",
        "PYTEST_ADDOPTS": "-q -p no:cacheprovider",
    }
    return subprocess.run(
        ["sh", "-c", command], cwd=tree, env=env, capture_output=True, text=True, check=False
    )


def _list_tracked_files(tree: Path, pattern: str) -> list[str]:
    out = subprocess.run(
        ["git", "-C", str(tree), "ls-files", pattern], capture_output=True, text=True, check=True
    )
    return out.stdout.split()


def _report_tool_missing(command: str) -> str | None:
    tool = shlex.split(command)[0]
    if tool in ("ruff", "mypy") and shutil.which(tool, path=str(BIN)) is None:
        return f"{tool} is not installed in {BIN}"
    return None


def _run_as_written(rule: str, command: str, tree: Path) -> list[str]:
    """Run the pack's command unchanged; it must exit 0."""
    proc = _run(command, tree)
    if proc.returncode != 0:
        return [f"{rule}: `{command}` exited {proc.returncode}\n{proc.stdout}{proc.stderr}"]
    return []


def check_py_001(rule: str, command: str, tree: Path) -> list[str]:
    # PY-001: "`ruff check --select D .` passes with pydocstyle convention pep257 for public names;
    # test files are exempt from docstrings wherever they are". Ruff takes the convention and the
    # test exemption from config, so they are passed inline instead of the tree's own (absent) config.
    exclude = " ".join(
        f"--extend-exclude '{glob}'"
        for glob in ("**/test_*.py", "**/*_test.py", "**/tests/**", "**/conftest.py")
    )
    ruff_command = command.replace(
        "ruff check",
        f"ruff check --isolated --config 'lint.pydocstyle.convention = \"pep257\"' {exclude}",
        1,
    )
    return _run_as_written(rule, ruff_command, tree)


def check_py_014(rule: str, command: str, tree: Path) -> list[str]:
    # PY-014: "mypy .; inspect public parameters and return types for missing annotations; test files
    # are exempt from disallow_untyped_defs and disallow_incomplete_defs". So: the command as written,
    # then the same command with those two flags on everything except test files.
    failures = _run_as_written(rule, command, tree)
    strict = command.replace(
        "mypy",
        "mypy --disallow-untyped-defs --disallow-incomplete-defs "
        f"--exclude {shlex.quote(TEST_FILE_REGEX)}",
        1,
    )
    return failures + _run_as_written(rule, strict, tree)


def check_py_004(rule: str, command: str, tree: Path) -> list[str]:
    # PY-004: "ruff check . && ruff format --check ." Ruff's default rule set is small, so the cases
    # are also held to the pycodestyle, pyflakes and isort rules the repo's own config selects.
    extra = command.split("&&", 1)[0].replace("ruff check", "ruff check --select E,F,W,I", 1)
    return _run_as_written(rule, command, tree) + _run_as_written(rule, extra, tree)


def check_sh_002(rule: str, command: str, tree: Path) -> list[str]:
    # SH-002: "shellcheck scripts/*.sh" applies only if the tree has shell scripts; check them all.
    scripts = _list_tracked_files(tree, "*.sh")
    if not scripts:
        return []
    if shutil.which("shellcheck") is None:
        return [f"{rule}: the tree has shell scripts but shellcheck is not installed"]
    return _run_as_written(rule, "shellcheck " + " ".join(shlex.quote(s) for s in scripts), tree)


def check_doc(rule: str, command: str, tree: Path) -> list[str]:
    # DOC-001/002/003 are about markdown files and apply only if the tree has any. Their commands
    # print offenders instead of failing, so the verdict is read from stdout:
    #   DOC-001 "`git ls-files '*CLAUDE.md'` is empty"
    #   DOC-002 "`ls *.md` at the root returns only README.md and AGENTS.md"
    #   DOC-003 "`grep -rniE ...` returns nothing unjustified" (any hit counts: a fixture has no excuse)
    if not _list_tracked_files(tree, "*.md"):
        return []
    out = _run(command, tree).stdout.split()
    if rule == "DOC-002":
        out = [name for name in out if name not in ("README.md", "AGENTS.md")]
    return [f"{rule}: `{command}` printed {out}"] if out else []


HANDLERS: dict[str, Callable[[str, str, Path], list[str]]] = {
    "ENG-007": _run_as_written,
    "PY-001": check_py_001,
    "PY-004": check_py_004,
    "PY-005": _run_as_written,
    "PY-014": check_py_014,
    "SH-002": check_sh_002,
    "DOC-001": check_doc,
    "DOC-002": check_doc,
    "DOC-003": check_doc,
}


def run_pack_checks(tree: Path) -> tuple[list[str], list[str]]:
    """Run every runnable MUST check on `tree`; return (failures, skipped reasons).

    `tree` must be a git work tree. Rules with no handler are failures, not skips.
    """
    failures: list[str] = []
    skipped: list[str] = []
    for rule, command in list_pack_commands().items():
        handler = HANDLERS.get(rule)
        if handler is None:
            failures.append(f"{rule}: no way to run `{command}`; add it to tests/pack_checks.py")
        elif missing := _report_tool_missing(command):
            skipped.append(f"{rule}: {missing}")
        else:
            failures += handler(rule, command, tree)
    return failures, skipped
