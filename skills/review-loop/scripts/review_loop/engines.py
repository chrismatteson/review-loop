"""Reviewer engines: the installed agent CLIs that run a judge in a snapshot.

Selection prefers a different engine than the host's, so the reviewer does not share the author's blind
spots, and falls back to the same engine (a fresh process is a fresh context). No API keys are read, and
the usual ones are removed from what the reviewer inherits (`API_KEY_VARS`, `remove_api_keys`): each
CLI uses whatever login it already has. Every reviewer process gets `REVIEW_LOOP_REVIEWER=1`, which makes
the hooks installed for the same CLI return at once instead of reviewing the reviewer.
"""

from __future__ import annotations

import os
import shutil
import tempfile
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from . import procs
from .config import DEFAULT_REVIEWER_TIMEOUT, ReviewerConfig
from .textio import read_text

REVIEWER_ENV = "REVIEW_LOOP_REVIEWER"
# Preferred reviewer per host: another engine first, the host's own last.
PREFERENCE = {
    "claude": ["codex", "antigravity", "claude"],
    "codex": ["claude", "antigravity", "codex"],
    "antigravity": ["claude", "codex", "antigravity"],
}
_BINARIES = {"claude": "claude", "codex": "codex", "antigravity": "agy"}


AGY_INSTRUCTION = "Read the review prompt in {file} and follow it."


def _locate_agy_prompt_file(outfile: Path) -> Path:
    return outfile.with_name("prompt.md")


class EngineError(Exception):
    """The engine could not be selected, did not run, timed out or exited non-zero."""


class EngineTimeout(EngineError):
    """The engine ran past `[reviewer] timeout` and was killed (`procs.ProcessTimeout`)."""


@dataclass(frozen=True)
class Engine:
    """A reviewer engine: which binary, and how to run it on a prompt."""

    name: str
    command: tuple[str, ...] = ()  # only for the custom engine

    @property
    def binary(self) -> str:
        """Return the executable this engine runs."""
        return self.command[0] if self.name == "custom" else _BINARIES[self.name]

    def is_available(self) -> bool:
        """Return whether the binary is on PATH (and, for codex, logged in)."""
        if shutil.which(self.binary) is None:
            return False
        if self.name == "codex":
            # `codex exec` fails late and obscurely when logged out; ask first.
            try:
                probe = procs.run_process(
                    [self.binary, "login", "status"],
                    cwd=None,
                    timeout=30,
                    env=_build_reviewer_env(),
                )
            except (OSError, procs.ProcessTimeout):
                return False
            return probe.returncode == 0
        return True

    def build_argv(
        self, cwd: Path, outfile: Path, model: str, prompt: str
    ) -> tuple[list[str], str | None]:
        """Return (argv, stdin text); no prompt is ever an argv element (the OS caps their size)."""
        if self.name == "claude":
            argv = [
                _BINARIES["claude"],
                "-p",
                "--output-format",
                "text",
                "--permission-mode",
                "bypassPermissions",
                "--settings",
                '{"disableAllHooks":true}',
            ]
            return argv + (["--model", model] if model else []), prompt
        if self.name == "codex":
            argv = [
                _BINARIES["codex"],
                "exec",
                "-s",
                "workspace-write",
                "--ephemeral",
                "--disable",
                "hooks",
            ]
            argv += ["--skip-git-repo-check", "-C", str(cwd), "-o", str(outfile)]
            return argv + (["-m", model] if model else []) + ["-"], prompt
        if self.name == "antigravity":
            # Flags are unverified: best effort until the CLI's headless mode is documented.
            # One argv element is capped near 128 KiB on Linux and prompts are far larger, so `-p`
            # names a file (`run` writes it) and the same text is also sent on stdin; if the CLI
            # reads neither, the reply has no verdict and the review is undecided, never a pass.
            return [
                _BINARIES["antigravity"],
                "-p",
                AGY_INSTRUCTION.format(file=_locate_agy_prompt_file(outfile)),
            ], prompt
        return list(self.command), prompt

    def run(
        self,
        prompt: str,
        cwd: Path,
        model: str = "",
        timeout: int = DEFAULT_REVIEWER_TIMEOUT,
        scratch: Path | None = None,
    ) -> str:
        """Run the engine on `prompt` with `cwd` as its working tree and return its reply text.

        `scratch` is where the reply file directory goes (the review's own dir, so a killed review
        leaves nothing in $TMPDIR); None means the system temp dir.
        """
        with tempfile.TemporaryDirectory(prefix="review-loop-reply-", dir=scratch) as replies:
            outfile = Path(replies) / "reply.txt"
            if self.name == "antigravity":
                _locate_agy_prompt_file(outfile).write_text(prompt, encoding="utf-8")
            argv, stdin = self.build_argv(cwd, outfile, model, prompt)
            stdout = _run_process(argv, stdin, cwd, timeout, self.name)
            if self.name == "codex":
                return read_text(outfile, EngineError, errors="replace")  # relayed, not parsed here
            return stdout


# Removed from every reviewer's environment. review-loop runs on the CLIs' own subscription logins; a key
# left in the author's shell would otherwise switch the reviewer CLI to API billing without anyone
# choosing it (claude, for one, prefers ANTHROPIC_API_KEY over its login).
API_KEY_VARS = (
    "ANTHROPIC_API_KEY",
    "ANTHROPIC_AUTH_TOKEN",
    "OPENAI_API_KEY",
    "CODEX_API_KEY",
    "GEMINI_API_KEY",
    "GOOGLE_API_KEY",
)


def remove_api_keys(env: Mapping[str, str]) -> dict[str, str]:
    """Return a copy of `env` without the `API_KEY_VARS` names; their values are never looked at."""
    return {name: value for name, value in env.items() if name not in API_KEY_VARS}


def _build_reviewer_env() -> dict[str, str]:
    return {**remove_api_keys(os.environ), REVIEWER_ENV: "1"}


def _run_process(argv: list[str], stdin: str | None, cwd: Path, timeout: int, name: str) -> str:
    try:
        proc = procs.run_process(
            argv, cwd=cwd, timeout=timeout, stdin=stdin, env=_build_reviewer_env()
        )
    except OSError as exc:
        raise EngineError(f"{name}: could not start {argv[0]}: {exc}") from exc
    except procs.ProcessTimeout as exc:
        raise EngineTimeout(f"{name}: timed out after {timeout}s") from exc
    out = proc.stdout.decode("utf-8", errors="replace")
    if proc.returncode != 0:
        raise EngineError(
            _describe_exit(
                name, proc.returncode, out, proc.stderr.decode("utf-8", errors="replace")
            )
        )
    return out


def _describe_exit(name: str, returncode: int, out: str, err: str) -> str:
    # The claude CLI reports "Not logged in" on stdout and leaves stderr empty, so fall back to stdout.
    detail = (err.strip() or out.strip())[-500:]
    message = f"{name}: exited {returncode}: {detail}"
    if "not logged in" in f"{out}\n{err}".lower():
        message += (
            "\nhint: the reviewer CLI is not authenticated in the hook's environment. Log in with the "
            "CLI's own login, or set `[reviewer] command`. An auth token passed only through an env var "
            "(such as CLAUDE_CODE_OAUTH_TOKEN) may not reach hook subprocesses."
        )
    return message


def choose_engine(reviewer: ReviewerConfig, host: str) -> Engine:
    """Return the engine to review with, per `[reviewer] engine` and the host."""
    # A command always wins, even over a named engine: it is the more specific setting, and ignoring it
    # would silently send the code to a model the user did not choose.
    if reviewer.command:
        return Engine("custom", tuple(reviewer.command))
    if reviewer.engine == "custom":
        raise EngineError('[reviewer] engine = "custom" needs `command`')
    if reviewer.engine != "auto":
        engine = Engine(reviewer.engine)
        if not engine.is_available():
            raise EngineError(
                f"reviewer engine {reviewer.engine} is not available (not on PATH or not logged in)"
            )
        return engine
    for name in PREFERENCE.get(host, ["claude", "codex", "antigravity"]):
        if (engine := Engine(name)).is_available():
            return engine
    raise EngineError("no reviewer engine available: install and log in to claude, codex or agy")
