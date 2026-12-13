"""The mechanical pre-review gate: no model, so a failure here costs no judge calls.

Checks, in order: every pinned file (criteria, repo and user config, brief, their standards packs)
and git's filter and attributes configuration match their pin; no tracked file is edited while hidden
from git (skip-worktree/assume-unchanged); no ignored file is one test tooling loads
(`gitwork.AUTOLOADED_FILES`); the configured check commands pass; tests were not weakened versus the
base; and (optionally) everything is committed.
Test weakening is ported from the factory's `_gate_tests.py` (the weakening part only, not fail-to-pass).
"""

from __future__ import annotations

import ast
import difflib
import fnmatch
import re
import shlex
from pathlib import Path

from . import gitwork, procs
from .config import (
    Config,
    locate_repo_config,
    locate_user_config,
    read_repo_config_text,
    read_user_config_text,
)
from .findings import Finding
from .standards import list_pack_files
from .state import (
    BRIEF_FILE,
    CONFIG_FILE,
    GIT_FILTERS_KEY,
    PINNED_NON_PACK_KEYS,
    USER_CONFIG_KEY,
    Task,
)

TAIL_CHARS = 3000
# "skip" or "remove" ("Never skip or weaken tests.") is the opposite of permission, so the line must start
# with the phrase.
_REMOVAL_PERMISSION = re.compile(
    r"^\s*(?:[-*]\s*)?Tests may be (?:removed|deleted):[ \t]*(?P<paths>\S.*)$", re.I | re.M
)
_JS_SKIPS = re.compile(r"\b(?:it|test|describe)\.(?:skip|todo)\b|\bx(?:it|describe|test)\(")
_JS_SUFFIXES = {".js", ".jsx", ".ts", ".tsx", ".mjs"}
# Test-skipping spellings in pytest and unittest: `pytest.skip(...)`, `@pytest.mark.skipif`,
# `@unittest.skip`, `self.skipTest(...)`.
_PY_SKIPS = {"skip", "skipif", "skipUnless", "skipTest", "xfail", "importorskip", "expectedFailure"}


def is_test(path: str) -> bool:
    """Return whether `path` is a test file (factory `_is_test` rules)."""
    p = Path(path)
    return (
        "tests" in p.parts
        or "__tests__" in p.parts
        or p.name.startswith("test_")
        or ".test." in p.name
        or ".spec." in p.name
        or p.name.endswith(("_test.py", ".tftest.hcl"))
        or p.name == "conftest.py"
    ) and p.suffix in {".py", ".js", ".jsx", ".ts", ".tsx", ".mjs", ".sh", ".hcl"}


def _parse_python(text: str) -> ast.Module:
    """Return the AST of Python source; raise SyntaxError for any source `ast.parse` cannot take.

    `ast.parse` also fails with ValueError (a null byte), MemoryError or RecursionError (source nested
    too deeply for the parser or the AST builder). The agent wrote that file, so each of those is the
    same "does not parse" finding as a SyntaxError, not a crash of the hook.
    """
    try:
        return ast.parse(text)
    except SyntaxError:
        raise
    except (ValueError, MemoryError, RecursionError) as exc:
        raise SyntaxError(f"{type(exc).__name__}: {exc}") from exc


def _find_test_functions(text: str) -> dict[str, ast.FunctionDef | ast.AsyncFunctionDef]:
    """Return `test*` functions of Python source, keyed by class-qualified name."""

    def collect(
        node: ast.AST, prefix: str = ""
    ) -> dict[str, ast.FunctionDef | ast.AsyncFunctionDef]:
        found: dict[str, ast.FunctionDef | ast.AsyncFunctionDef] = {}
        for child in ast.iter_child_nodes(node):
            if isinstance(child, ast.ClassDef):
                found.update(collect(child, prefix + child.name + "."))
            elif isinstance(
                child, ast.FunctionDef | ast.AsyncFunctionDef
            ) and child.name.startswith("test"):
                found[prefix + child.name] = child
        return found

    return collect(_parse_python(text))


def list_defined_tests(text: str) -> dict[str, int]:
    """Return `test*` function names (class-qualified) -> line, from Python source."""
    return {name: fn.lineno for name, fn in _find_test_functions(text).items()}


def _count_assertions(fn: ast.AST) -> int:
    """Count `assert` statements, `assert*` calls (`self.assertEqual`, helpers) and `pytest.raises`."""
    count = 0
    for node in ast.walk(fn):
        if isinstance(node, ast.Assert):
            count += 1
        elif isinstance(node, ast.Call):
            func = node.func
            name = func.attr if isinstance(func, ast.Attribute) else getattr(func, "id", "")
            if name.startswith("assert") or name in ("raises", "warns"):
                count += 1
    return count


def count_assertions_per_test(text: str) -> dict[str, tuple[int, int]]:
    """Return test name -> (assertion count, line) from Python source."""
    return {
        name: (_count_assertions(fn), fn.lineno) for name, fn in _find_test_functions(text).items()
    }


def find_skip_lines(text: str, suffix: str) -> list[int]:
    """Return the line numbers of skip markers in the code itself; the word in a comment is not one."""
    if suffix in _JS_SUFFIXES:
        return [text.count("\n", 0, m.start()) + 1 for m in _JS_SKIPS.finditer(text)]
    if suffix != ".py":
        return []
    lines = []
    for node in ast.walk(_parse_python(text)):
        if isinstance(node, ast.Attribute) and node.attr in _PY_SKIPS:
            lines.append(node.lineno)
        elif (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Name)
            and node.func.id in _PY_SKIPS
        ):
            lines.append(node.lineno)
        elif isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef):
            lines += [
                d.lineno
                for d in node.decorator_list
                if isinstance(d, ast.Name) and d.id in _PY_SKIPS
            ]
    return sorted(lines)


def _make_gate_finding(title: str, breaks: str, evidence: str) -> Finding:
    return Finding("gate", title, breaks, evidence, True, "gate")


def _read_file(path: Path) -> str | None:
    if not path.is_file():
        return None
    try:
        return path.read_text(encoding="utf-8", errors="replace")
    except (
        PermissionError
    ) as exc:  # the agent's to fix: blocks, where an OSError would allow the stop
        raise gitwork.UnreadableFile(str(path)) from exc


def _make_manifest_key(root: Path, path: Path) -> str:
    """Return `path` relative to the repo when it is inside it (portable in reports), else absolute."""
    resolved = path.resolve()
    try:
        return resolved.relative_to(root.resolve()).as_posix()
    except ValueError:
        return str(resolved)


def collect_pinned_files(root: Path, criteria_path: str, config: Config) -> dict[str, str]:
    """Return every file the agent could edit to loosen its own review, keyed by path, with its text.

    That is the criteria, the repo config, the user config (under `USER_CONFIG_KEY`: the agent runs as
    the user, so it can write that file as easily as the repo's), `.review-loop/BRIEF.md` and each
    standards pack file either config names (a directory pack expanded to its files). `pin` freezes this
    map and the gate compares it with the live one. The configs and the brief are optional and read as
    "" when absent; a criteria or pack file that is not there is left out, so the comparison reports it
    as deleted. Git's filter and attributes configuration is pinned with them (`GIT_FILTERS_KEY`).
    """
    files = {
        CONFIG_FILE: read_repo_config_text(root),
        USER_CONFIG_KEY: read_user_config_text(),
        BRIEF_FILE: _read_file(root / BRIEF_FILE) or "",
        GIT_FILTERS_KEY: gitwork.read_filter_config(root),
    }
    criteria = _read_file(root / criteria_path)
    if criteria is not None:
        files[criteria_path] = criteria
    # The built-in layer's packs ship with review-loop, outside anything the review is about.
    pinned_layers = {str(locate_repo_config(root)), str(locate_user_config())}
    for layer in config.standards_layers:
        if layer.source not in pinned_layers:
            continue
        for path in list_pack_files(layer):
            text = _read_file(path)
            if text is not None:
                files[_make_manifest_key(root, path)] = text
    return files


def label_pinned_file(key: str, criteria_path: str) -> str:
    """Return what a pinned file is, for the agent and the human: criteria, config, a pack..."""
    labels = {
        criteria_path: "criteria",
        CONFIG_FILE: "config",
        USER_CONFIG_KEY: "user config",
        BRIEF_FILE: "brief",
        GIT_FILTERS_KEY: "git filter/attributes configuration",
    }
    return labels.get(key, f"standards pack {key}")


def _describe_change(before: str | None, after: str | None) -> str:
    if after is None:
        return "deleted"
    if not after.strip():
        return "emptied"
    return "added" if before is None else "changed"


def _check_pinned(root: Path, task: Task, config: Config) -> list[Finding]:
    """Block on every pinned file that differs from its pinned text; the review keeps using the pinned one."""
    criteria_path = task["criteria_path"]
    pinned: dict[str, str] = task["pinned"]
    live = collect_pinned_files(root, criteria_path, config)
    first = [criteria_path, *PINNED_NON_PACK_KEYS]
    keys = first + sorted((pinned.keys() | live.keys()) - set(first))
    findings = []
    for key in keys:
        before, after = pinned.get(key), live.get(key)
        if before == after:
            continue
        if key == criteria_path and not (after or "").strip():
            findings.append(
                _make_gate_finding(
                    f"criteria file {key} is missing or empty",
                    f"acceptance: {key}",
                    f"missing: {key}",
                )
            )
            continue
        diff = "".join(
            difflib.unified_diff(
                (before or "").splitlines(keepends=True),
                (after or "").splitlines(keepends=True),
                "pinned",
                "current",
            )
        )
        if key == GIT_FILTERS_KEY:
            # The diff's changed lines, without its two file headers: each is one config entry or one
            # line of an attributes file.
            what = [line.rstrip("\n") for line in diff.splitlines(keepends=True)[2:]]
            what = [line for line in what if line[:1] in ("+", "-")]
            # Not the agent's to amend on its own: it is how git reads every file, not a review input.
            findings.append(
                _make_gate_finding(
                    "git filter/attributes configuration changed since pin",
                    "rule: every change is reviewed",
                    f"git filter/attributes configuration changed since pin: {'; '.join(what)}; undo "
                    "it, or ask the user to run `review-loop pin --amend --reason ...`",
                )
            )
            continue
        how = _describe_change(before, after)
        where = f"missing: {key}" if after is None else f"file: {key}:1"
        findings.append(
            _make_gate_finding(
                f"{label_pinned_file(key, criteria_path)} {how} since pin without `review-loop pin --amend`",
                f"acceptance: {key}",
                f"{where} -- {how} since pin; run `review-loop pin --amend --reason ...`\n{diff}",
            )
        )
    return findings


def _run_check(root: Path, command: str, timeout: int) -> Finding | None:
    argv = shlex.split(command)
    try:
        proc = procs.run_process(argv, cwd=root, timeout=timeout)
    except procs.ProcessTimeout:
        output = f"timed out after {timeout}s"
    except OSError as exc:
        output = f"could not run: {exc}"
    else:
        if proc.returncode == 0:
            return None
        printed = (proc.stdout + proc.stderr).decode("utf-8", errors="replace")
        output = f"exit {proc.returncode}\n{printed}"
    return _make_gate_finding(
        f"check failed: {command}",
        "rule: failing test",
        f"command: {command} | output: {output[-TAIL_CHARS:].strip()}",
    )


def _parse_removal_patterns(criteria: str) -> list[str]:
    patterns = []
    for match in _REMOVAL_PERMISSION.finditer(criteria):
        patterns += [p.strip().strip("`") for p in match.group("paths").split(",") if p.strip()]
    return patterns


_WEAKENED = "rule: never delete, skip or weaken a test"


def _find_weakened_tests(root: Path, base: str, criteria: str) -> list[Finding]:
    allowed = _parse_removal_patterns(criteria)
    findings: list[Finding] = []
    for change in gitwork.list_changes_since(root, base):
        # A rename is judged under both names: moving a test out of the test tree deletes it as a test
        # just as surely as `rm` does, and the new name alone would not show it.
        moved_out = is_test(change.old) and not is_test(change.path)
        if not (moved_out or is_test(change.path)):
            continue
        if any(fnmatch.fnmatch(change.old if moved_out else change.path, p) for p in allowed):
            continue
        if moved_out:
            findings.append(
                _make_gate_finding(
                    f"test file deleted (moved out of the test tree): {change.old}",
                    _WEAKENED,
                    f"file: {change.old}:1 -- a test at base, now {change.path}, which is not one",
                )
            )
            continue
        findings += _find_weakening_in_file(root, base, change)
    return findings


def _find_weakening_in_file(root: Path, base: str, change: gitwork.Change) -> list[Finding]:
    before = gitwork.read_file_at(root, base, change.old)
    # Followed: a test file that is a symlink to one is still a test file.
    content = gitwork.read_working_file(root, change.path, follow=True)
    after = content.decode("utf-8", errors="replace") if content is not None else None
    breaks = _WEAKENED
    if before is None and after is None:
        return []
    if after is None:
        return [
            _make_gate_finding(
                f"test file deleted: {change.path}",
                breaks,
                f"file: {change.old}:1 -- present at base, gone now",
            )
        ]
    suffix = Path(change.path).suffix
    findings = []
    try:
        if before is not None and suffix == ".py":
            lost = {
                n: line
                for n, line in list_defined_tests(before).items()
                if n not in list_defined_tests(after)
            }
            findings += [
                _make_gate_finding(
                    f"test removed: {name}",
                    breaks,
                    f"file: {change.old}:{line} -- {name} is no longer defined",
                )
                for name, line in lost.items()
            ]
            now_counts = count_assertions_per_test(after)
            findings += [
                _make_gate_finding(
                    f"assertions removed from {name}",
                    breaks,
                    f"file: {change.path}:{now_counts[name][1]} -- {name} had {old} assertion(s) "
                    f"at base, has {now_counts[name][0]} now",
                )
                for name, (old, _) in count_assertions_per_test(before).items()
                if name in now_counts and now_counts[name][0] < old
            ]
        now = find_skip_lines(after, suffix)
        if len(now) > (len(find_skip_lines(before, suffix)) if before is not None else 0):
            findings.append(
                _make_gate_finding(
                    f"skip marker added in {change.path}",
                    breaks,
                    f"file: {change.path}:{now[0]} -- skip or xfail marker",
                )
            )
    except SyntaxError as exc:
        findings.append(
            _make_gate_finding(
                f"test file does not parse: {change.path}",
                breaks,
                f"file: {change.path}:{exc.lineno or 1} -- {exc.msg}",
            )
        )
    return findings


def run_gate(root: Path, task: Task, config: Config) -> list[Finding]:
    """Return the blocking findings of the mechanical gate; empty means the judges may run."""
    findings = _check_pinned(root, task, config)
    hidden = gitwork.list_hidden_changes(root)
    if hidden:
        # The judges read `git diff`, which skips these files, so the edit would go unreviewed.
        findings.append(
            _make_gate_finding(
                "edits hidden from git",
                "rule: every change is reviewed",
                # Two commands: given both flags in one run, update-index clears only assume-unchanged.
                f"{', '.join(hidden)}: hidden from git with skip-worktree/assume-unchanged; clear it with "
                "`git update-index --no-skip-worktree <path>` and "
                "`git update-index --no-assume-unchanged <path>`",
            )
        )
    ignored = gitwork.list_ignored_autoloaded(root)
    if ignored:
        # The checks below run with these files loaded, and the judges' snapshot has none of them.
        findings.append(
            _make_gate_finding(
                "ignored files that test tooling loads",
                "rule: every change is reviewed",
                f"{', '.join(ignored)}: ignored by git, so no judge sees them, but test runners or "
                "Python load them when the gate's checks run; delete them, or stop ignoring them so "
                "they are reviewed",
            )
        )
    for command in config.gate.checks:
        failed = _run_check(root, command, config.gate.check_timeout)
        if failed:
            findings.append(failed)
    # The pinned criteria, so an edit that grants "Tests may be removed" is not honoured before it is amended.
    findings += _find_weakened_tests(root, task["base"], task["pinned"][task["criteria_path"]])
    if config.gate.require_commit and gitwork.has_uncommitted_changes(root):
        findings.append(
            _make_gate_finding(
                "uncommitted changes",
                "rule: require_commit",
                "command: git status --porcelain | output: tracked files differ from HEAD",
            )
        )
    return findings
