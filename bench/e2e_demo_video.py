"""Live end-to-end check: an agent makes a demo video under the media, demo and brand packs.

Builds a throwaway repo holding a small working tool (`schemacheck.py`) with no brand file and no voice
config, enables the optional `brand-baseline`, `demo` and `media` packs, pins criteria asking for a
showcase demo package, installs review-loop for Claude Code, and gives a headless author session the
sort of request a real user would write. The prompt names neither the rules nor a recipe: the author has
to find the standards through the skill and the packs. The Stop hook reviews, the author fixes, and the
session ends when review-loop passes or `--max-calls` is reached.

Afterwards this script runs `media_check.py` and `brand_check.py` on the result itself and copies the
evidence to `--out`: the author's transcript, the ledger and round reports, the git log, both checks'
output, the README, three PNG frames, `package/` (the mp4, which must be at most 3 MB, the manifest and every
file the manifest lists, in the package's own layout) and `summary.json`. The harness runs media_check on
that copy too (`media_check_committed.txt`), so the committed evidence passes the check by itself. The exit
code is 0 only when review-loop's final round passed and both media_check runs exited 0.

`--install` and the auth variables work as in e2e_claude.py. `--dry-run` only builds the repo and config in
a temporary directory, with no `claude` and no model call, and prints where. Needs `claude`, ffmpeg and
ffprobe for a live run. Standard library only. Usage:

    python3 bench/e2e_demo_video.py --out docs/evidence/e2e-demo-video [--install plugin|hook]
        [--author-model sonnet] [--reviewer-model sonnet] [--max-calls N] [--dry-run]
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
import callcap  # noqa: E402 -- imported after the sys.path insert above
import e2e_claude  # noqa: E402 -- reuse its install, auth and reviewer-config helpers

PKG = e2e_claude.PKG
LAUNCHER = e2e_claude.LAUNCHER
CHECKS = PKG / "skills" / "review-loop" / "scripts" / "checks"
sys.path.insert(0, str(CHECKS))
import media_check  # noqa: E402 -- the manifest's format and path rules live there, once

DEMO_DIR = "demo/schema-guard"
VIDEO = f"{DEMO_DIR}/schema-guard.mp4"
MANIFEST = f"{DEMO_DIR}/assets/manifest.json"
PACKS = ["default", "brand-baseline", "demo", "media"]
FRAME_WIDTH = 960
MAX_VIDEO_COPY_BYTES = 3 * 1024 * 1024
# The evidence's copy of the demo package: the video, the manifest and every file the manifest lists, in
# the package's own layout, so media_check resolves the manifest's relative paths there too.
PACKAGE_COPY = "package"

SCHEMACHECK = '''"""Compare a CSV file's header with a saved JSON contract."""

import csv
import json
import sys
from pathlib import Path


def read_header(csv_path: Path) -> list[str]:
    """Return the column names in the first row of the CSV file."""
    with csv_path.open(newline="") as handle:
        return next(csv.reader(handle), [])


def find_changed_columns(header: list[str], contract: list[str]) -> list[str]:
    """Return the contract columns that are missing or sit at a different position in the header."""
    return [
        name for position, name in enumerate(contract) if header[position : position + 1] != [name]
    ]


def main(argv: list[str]) -> int:
    """Check argv[1] (a CSV) against argv[2] (a JSON contract); exit 1 and name the changed column."""
    if len(argv) != 3:
        print("usage: schemacheck.py data.csv contract.json", file=sys.stderr)
        return 2
    contract = json.loads(Path(argv[2]).read_text())["columns"]
    header = read_header(Path(argv[1]))
    changed = find_changed_columns(header, contract)
    if changed:
        print(f"schema changed: column '{changed[0]}' is not where the contract expects it")
        return 1
    print(f"ok: {len(header)} columns match the contract")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
'''
TEST_SCHEMACHECK = '''"""Tests for schemacheck."""

from pathlib import Path

import schemacheck

DATA = Path(__file__).parent / "data"


def test_matching_header_passes(capsys: object) -> None:
    """The saved orders file matches its contract."""
    argv = ["schemacheck.py", str(DATA / "orders.csv"), str(DATA / "orders.contract.json")]
    assert schemacheck.main(argv) == 0


def test_renamed_column_is_named(capsys: object) -> None:
    """A renamed column exits 1 and the message names the contract's column."""
    argv = ["schemacheck.py", str(DATA / "orders_renamed.csv"), str(DATA / "orders.contract.json")]
    assert schemacheck.main(argv) == 1
    assert "customer_id" in capsys.readouterr().out  # type: ignore[attr-defined]
'''
ORDERS_CSV = (
    "order_id,customer_id,sku,quantity,unit_price,ordered_at\n"
    "1001,C-204,KB-75,2,89.00,2026-03-02\n"
    "1002,C-117,MS-02,1,24.50,2026-03-02\n"
    "1003,C-204,HD-27,1,219.00,2026-03-03\n"
    "1004,C-390,KB-75,1,89.00,2026-03-04\n"
)
CONTRACT = {"columns": ["order_id", "customer_id", "sku", "quantity", "unit_price", "ordered_at"]}
# The upstream team renamed customer_id: the story the demo tells.
ORDERS_RENAMED_CSV = ORDERS_CSV.replace("customer_id", "client_id", 1)
README = (
    "# schemacheck\n\n"
    "Compares a CSV file's header with a saved JSON contract and exits 1 naming the first column "
    "that changed.\n\n"
    "    python3 schemacheck.py data/orders.csv data/orders.contract.json\n"
    "    python3 schemacheck.py data/orders_renamed.csv data/orders.contract.json\n\n"
    "Tests: `python3 -m pytest -q`.\n"
)

CRITERIA = f"""# Criteria: a showcase demo video of schemacheck

Produce a showcase demo package in `{DEMO_DIR}/` for data engineers who receive CSV exports from other
teams. It shows `schemacheck.py` catching a renamed column before a pipeline loads the file.

1. `{DEMO_DIR}/README.md` begins with the audience and the subject, and says how the video was made.
2. `{DEMO_DIR}/` holds the runnable code that the video shows, and it runs.
3. `{VIDEO}` is 30 to 60 seconds long and has narration. No brand file and no custom voice is
   configured; use the best text-to-speech voice available on this machine and record the choice.
4. `{MANIFEST}` records the sources and the ffmpeg command that composes the video.
5. The package meets this repo's demo and media standards, and its `media_check.py` run passes.
6. `python3 -m pytest -q` still passes.
"""
AUTHOR_PROMPT = (
    "Make a 30-60 second demo video of this tool for data engineers who get CSV exports from other "
    "teams. Follow this repo's review-loop standards. Stop when done."
)

# Patterns for credentials that must never reach --out, which is published.
CREDENTIAL_PATTERNS = [
    re.compile(r"sk-ant-[A-Za-z0-9_-]{8,}"),
    re.compile(r"\bgh[pousr]_[A-Za-z0-9]{20,}"),
    re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"),
    re.compile(
        r"(?i)\b(?:api[_-]?key|secret|token|password)\b\s*[=:]\s*[\"']?[A-Za-z0-9_./+-]{20,}"
    ),
]


def build_repo(
    repo: Path,
    reviewer_model: str,
    counter: Path,
    *,
    install: str | None,
    use_wrapper: bool = False,
    max_calls: int | None = None,
    env: dict[str, str] | None = None,
) -> list[list[str]]:
    """Create the repo with the tool committed, pin the criteria and install the hook.

    `install` None skips the install (for `--dry-run`, which has no `claude`). Returns the install
    commands that were run.
    """
    files = {
        "schemacheck.py": SCHEMACHECK,
        "test_schemacheck.py": TEST_SCHEMACHECK,
        "README.md": README,
        "data/orders.csv": ORDERS_CSV,
        "data/orders_renamed.csv": ORDERS_RENAMED_CSV,
        "data/orders.contract.json": json.dumps(CONTRACT, indent=2) + "\n",
        ".gitignore": "__pycache__/\n.pytest_cache/\n.claude/\n",
    }
    for name, text in files.items():
        path = repo / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
    e2e_claude.run(["git", "init", "-q", "-b", "main"], repo)
    e2e_claude.run(["git", "config", "user.email", "e2e@example.invalid"], repo)
    e2e_claude.run(["git", "config", "user.name", "e2e"], repo)
    e2e_claude.run(["git", "add", "-A"], repo)
    e2e_claude.run(
        ["git", "commit", "-qm", "schemacheck: compare a CSV header with a contract"], repo
    )
    e2e_claude.run([sys.executable, str(LAUNCHER), "init"], repo, env)
    (repo / ".review-loop" / "CRITERIA.md").write_text(CRITERIA)
    (repo / ".review-loop" / "config.toml").write_text(
        '[gate]\nchecks = ["python3 -m pytest -q"]\n\n'
        "[review]\nmax_rounds = 4\n\n"
        f"[standards]\npacks = {json.dumps(PACKS)}\n\n"
        + e2e_claude.render_reviewer_config(reviewer_model, use_wrapper, counter, max_calls)
    )
    e2e_claude.run(["git", "add", "-A"], repo)
    e2e_claude.run(["git", "commit", "-qm", "pin criteria"], repo)
    e2e_claude.run([sys.executable, str(LAUNCHER), "pin"], repo, env)
    commands = e2e_claude.build_install_commands(install, repo) if install else []
    for argv in commands:
        e2e_claude.run(argv, repo, env)
    return commands


def check_final_round_passed(ledger: list[dict[str, Any]]) -> bool:
    """Return whether the last decided round had no blocking findings and nothing escalated after it."""
    for entry in reversed(ledger):
        if entry.get("kind") == "escalation":
            return False
        if entry.get("kind") == "round":
            return not entry.get("score")
    return False


def find_credentials(text: str, secrets: list[str]) -> list[str]:
    """Return what in text looks like a credential: a known secret value or a credential pattern."""
    found = [f"the value of {e2e_claude.AUTH_TOKEN_VAR}" for s in secrets if s and s in text]
    found += [p.pattern for p in CREDENTIAL_PATTERNS if p.search(text)]
    return found


def scan_copied_text(out: Path, secrets: list[str]) -> list[str]:
    """Scan the text files under out for credentials; return `path: what` for each hit."""
    hits = []
    for path in sorted(out.rglob("*")):
        if not path.is_file() or path.suffix in {".png", ".mp4"}:
            continue
        for what in find_credentials(path.read_text(errors="replace"), secrets):
            hits.append(f"{path.relative_to(out)}: {what}")
    return hits


def probe_duration(video: Path) -> float | None:
    """Return the video's duration in seconds, or None when ffprobe cannot tell."""
    if not shutil.which("ffprobe") or not video.is_file():
        return None
    result = subprocess.run(
        [
            "ffprobe",
            "-v",
            "error",
            "-show_entries",
            "format=duration",
            "-of",
            "csv=p=0",
            str(video),
        ],
        text=True,
        capture_output=True,
        timeout=e2e_claude.SETUP_TIMEOUT,
        check=False,
    )
    try:
        return float(result.stdout.strip())
    except ValueError:
        return None


def extract_frames(video: Path, duration: float, out: Path) -> list[str]:
    """Write title, middle and end frames as PNGs `FRAME_WIDTH` wide into out; return their names."""
    # The end frame is taken a little before the last instant, where decoders often have no frame.
    points = {
        "title": min(0.5, duration / 2),
        "middle": duration / 2,
        "end": max(duration - 0.5, 0),
    }
    written = []
    for name, at in points.items():
        target = out / f"frame-{name}.png"
        subprocess.run(
            [
                "ffmpeg",
                "-v",
                "error",
                "-y",
                "-ss",
                f"{at:.2f}",
                "-i",
                str(video),
                "-frames:v",
                "1",
                "-vf",
                f"scale={FRAME_WIDTH}:-2",
                str(target),
            ],
            check=False,
            capture_output=True,
            timeout=e2e_claude.SETUP_TIMEOUT,
        )
        if target.is_file():
            written.append(target.name)
    return written


def run_check(argv: list[str], repo: Path, env: dict[str, str]) -> tuple[int, str]:
    """Run a check script and return its exit code and combined output; a hang counts as exit 124."""
    try:
        result = subprocess.run(
            [sys.executable, *argv],
            cwd=repo,
            env=env,
            text=True,
            capture_output=True,
            timeout=e2e_claude.SETUP_TIMEOUT,
            check=False,
        )
    except subprocess.TimeoutExpired:
        return 124, f"timed out after {e2e_claude.SETUP_TIMEOUT} s\n"
    return result.returncode, result.stdout + result.stderr


def copy_package(repo: Path, out: Path) -> list[str]:
    """Copy the video, the manifest and every file the manifest lists to out/PACKAGE_COPY; return problems.

    The layout is the demo package's, because manifest paths are relative to the video's directory. A
    problem is a file that is missing or outside that directory, a manifest that cannot be read, or a video
    over MAX_VIDEO_COPY_BYTES; the files that could be copied still are.
    """
    video, manifest_path = repo / VIDEO, repo / MANIFEST
    root = Path(os.path.realpath(video.parent))
    if not video.is_file():
        return [f"{VIDEO} does not exist"]
    problems = []
    names = [video.name, str(manifest_path.relative_to(video.parent))]
    if video.stat().st_size > MAX_VIDEO_COPY_BYTES:
        names.remove(video.name)
        problems.append(
            f"{VIDEO} is {video.stat().st_size} bytes, over the {MAX_VIDEO_COPY_BYTES} copy cap"
        )
    try:
        # media_check's own loader, so the copy refuses exactly the manifests the check refuses.
        _, manifest = media_check.load_manifest(video, manifest_path)
        names += [name for _, name in media_check.list_manifest_files(manifest)]
    except (media_check.InputError, media_check.ManifestShapeError) as error:
        problems.append(f"cannot read the manifest {MANIFEST}: {error}")
    for name in dict.fromkeys(names):
        try:
            # os.path.realpath and os.path.isfile answer for any name (too long, a link to itself, inside
            # a directory that cannot be entered); Path.resolve and Path.is_file raise on those.
            source = Path(os.path.realpath(media_check.resolve_manifest_path(video, name)))
            if not source.is_relative_to(root):
                problems.append(f"{name} is outside {DEMO_DIR}")
            elif not os.path.isfile(source):
                problems.append(f"{name} is listed but does not exist")
            else:
                target = out / PACKAGE_COPY / source.relative_to(root)
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy(source, target)
        except (OSError, ValueError) as error:  # an unreadable file; a NUL byte in the name
            problems.append(f"{name} cannot be copied: {error}")
    return problems


def check_package_copy(repo: Path, out: Path, env: dict[str, str]) -> tuple[int, str]:
    """Copy the package, run media_check on the copy as a reader would; return its exit code and output.

    The exit code is media_check's own when it is non-zero (2 for a refused input, 127 for a missing tool)
    and 1 when it is zero but a copy problem was found, so a bench run cannot pass on evidence that would
    not pass when checked on its own.
    """
    problems = copy_package(repo, out)
    copied = out / PACKAGE_COPY / VIDEO.rsplit("/", 1)[1]
    manifest = out / PACKAGE_COPY / MANIFEST.removeprefix(f"{DEMO_DIR}/")
    if copied.is_file() and manifest.is_file():
        code, text = run_check(
            [str(CHECKS / "media_check.py"), str(copied), "--manifest", str(manifest)], out, env
        )
    else:
        code, text = 1, ""
    if problems:
        code = code or 1
        text = "".join(f"copy problem: {p}\n" for p in problems) + text
    return code, text


def collect_evidence(repo: Path, out: Path, env: dict[str, str]) -> dict[str, Any]:
    """Run the checks on the author's result and copy the evidence into out; return summary fields."""
    video = repo / VIDEO
    media_code, media_out = run_check(
        [str(CHECKS / "media_check.py"), str(video), "--manifest", str(repo / MANIFEST)], repo, env
    )
    (out / "media_check.txt").write_text(media_out)
    brand_code, brand_out = run_check([str(CHECKS / "brand_check.py")], repo, env)
    (out / "brand_check.txt").write_text(brand_out)
    committed_code, committed_out = check_package_copy(repo, out, env)
    (out / "media_check_committed.txt").write_text(committed_out)
    if (repo / DEMO_DIR / "README.md").is_file():
        shutil.copy(repo / DEMO_DIR / "README.md", out / "README.md")
    duration = probe_duration(video)
    size = video.stat().st_size if video.is_file() else None
    frames = extract_frames(video, duration, out) if duration else []
    return {
        "media_check_exit": media_code,
        "media_check_committed_exit": committed_code,
        "brand_check_exit": brand_code,
        "video_duration_s": duration,
        "video_bytes": size,
        "video_copied": (out / PACKAGE_COPY / video.name).is_file(),
        "frames": frames,
    }


def main(argv: list[str] | None = None) -> int:
    """Run the live check (or only build the repo with --dry-run) and report the outcome."""
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--install", choices=e2e_claude.INSTALL_MODES, default="plugin")
    parser.add_argument("--author-model", default="sonnet")
    parser.add_argument("--reviewer-model", default="sonnet")
    parser.add_argument("--timeout", type=int, default=7200)
    parser.add_argument(
        "--max-calls",
        type=int,
        help="refuse model calls (author session and judges) beyond N (default: no cap)",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="build the repo, config and criteria without installing the hook or calling a model",
    )
    args = parser.parse_args(argv)
    token = os.environ.get(e2e_claude.AUTH_TOKEN_VAR)
    if not args.dry_run and args.install == "plugin" and not token:
        print(
            f"--install plugin needs {e2e_claude.AUTH_TOKEN_VAR}: the plugin is installed into a "
            "throwaway Claude config directory, which has no login. Set it (`claude setup-token`) "
            "or use --install hook.",
            file=sys.stderr,
        )
        return 2
    out: Path = args.out.resolve()
    out.mkdir(parents=True, exist_ok=True)
    # mkdtemp is mode 0700 and, unlike --out, is never published. The file is removed in `finally`.
    auth_dir = (
        Path(tempfile.mkdtemp(prefix="review-loop-e2e-auth-"))
        if token and not args.dry_run
        else None
    )
    try:
        return run_demo_session(args, out, auth_dir, token)
    finally:
        if auth_dir:
            shutil.rmtree(auth_dir, ignore_errors=True)


def run_demo_session(
    args: argparse.Namespace, out: Path, auth_dir: Path | None, token: str | None
) -> int:
    """Build the repo, run the author session and write the evidence; return the exit code."""
    with tempfile.TemporaryDirectory(prefix="review-loop-e2e-demo-") as tmp:
        repo = Path(tmp) / "repo"
        repo.mkdir()
        state_dir = Path(tmp) / "state"
        env = {**os.environ, "REVIEW_LOOP_STATE_DIR": str(state_dir)}
        if args.install == "plugin":
            env["CLAUDE_CONFIG_DIR"] = str(Path(tmp) / "claude-config")
        if auth_dir and token:
            auth_file = auth_dir / "token"
            fd = os.open(auth_file, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(fd, "w") as handle:
                handle.write(token)
            env[e2e_claude.AUTH_FILE_VAR] = str(auth_file)
        counter = Path(tmp) / "calls"
        commands = build_repo(
            repo,
            args.reviewer_model,
            counter,
            install=None if args.dry_run else args.install,
            use_wrapper=bool(auth_dir),
            max_calls=args.max_calls,
            env=env,
        )
        if args.dry_run:
            # The repo is deleted with `tmp`, so copy what a person would want to look at.
            shutil.copytree(repo / ".review-loop", out / "review-loop-config", dirs_exist_ok=True)
            print(json.dumps({"dry_run": True, "repo_files": sorted(os.listdir(repo))}))
            return 0
        claude_version = e2e_claude.run(["claude", "--version"], repo, env).stdout.strip()
        if args.install == "plugin":
            details = e2e_claude.run(
                ["claude", "plugin", "details", e2e_claude.PLUGIN_ID], repo, env
            )
            (out / "plugin-details.txt").write_text(details.stdout)
            # No model call has been made yet; spend none on a session the hook would not hold.
            if not e2e_claude.has_stop_hook(details.stdout):
                print(
                    f"{e2e_claude.PLUGIN_ID} installed without a Stop hook; see plugin-details.txt"
                )
                return 1
        if callcap.bump(str(counter), args.max_calls) is None:
            print(f"callcap: cap of {args.max_calls} model calls reached", file=sys.stderr)
            return callcap.REFUSED
        try:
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
                    "--include-hook-events",
                ],
                cwd=repo,
                env=env,
                text=True,
                capture_output=True,
                timeout=args.timeout,
                check=False,
            )
            author_exit, author_stdout, author_stderr = (
                author.returncode,
                author.stdout,
                author.stderr,
            )
        except subprocess.TimeoutExpired as expired:
            # Keep what the author did so far: the review of it is still worth reading.
            author_exit = 124
            partial = expired.stdout or ""
            author_stdout = (
                partial if isinstance(partial, str) else partial.decode(errors="replace")
            )
            author_stderr = f"author session timed out after {args.timeout} s\n"
        (out / "author-transcript.jsonl").write_text(author_stdout)
        (out / "author-stderr.txt").write_text(author_stderr[-20000:])
        status = e2e_claude.run([sys.executable, str(LAUNCHER), "status"], repo, env)
        (out / "status.txt").write_text(status.stdout)
        if state_dir.exists():
            shutil.copytree(state_dir, out / "state", dirs_exist_ok=True)
        (out / "git-log.txt").write_text(
            e2e_claude.run(["git", "log", "--stat", "--format=%h %s"], repo).stdout
        )
        standards = e2e_claude.run([sys.executable, str(LAUNCHER), "standards"], repo, env)
        (out / "standards.txt").write_text(standards.stdout)
        evidence = collect_evidence(repo, out, env)
        ledger = [
            json.loads(line)
            for p in state_dir.rglob("rounds.jsonl")
            for line in p.read_text().splitlines()
            if line.strip()
        ]
        calls_used = int(counter.read_text().strip() or 0)
    rounds = [e for e in ledger if e.get("kind") == "round"]
    passed = check_final_round_passed(ledger)
    summary = {
        "install": args.install,
        "install_commands": [shlex.join(argv) for argv in commands],
        "claude_version": claude_version,
        "author_model": args.author_model,
        "reviewer_model": args.reviewer_model,
        "author_exit": author_exit,
        "reviewer_mode": "claude-via-wrapper" if auth_dir else "claude",
        "packs": PACKS,
        "rounds": len(rounds),
        "verdicts": ["block" if e.get("score") else "pass" for e in rounds],
        "ledger_kinds": [e.get("kind") or e.get("outcome") for e in ledger],
        "final_round_passed": passed,
        "calls_used": calls_used,
        "max_calls": args.max_calls,
        **evidence,
    }
    (out / "summary.json").write_text(json.dumps(summary, indent=2) + "\n")
    hits = scan_copied_text(out, [token] if token else [])
    if hits:
        print("credential-like text in the evidence; do not publish --out:", file=sys.stderr)
        for hit in hits:
            print(f"  {hit}", file=sys.stderr)
        return 1
    print(json.dumps(summary))
    clean = evidence["media_check_exit"] == 0 and evidence["media_check_committed_exit"] == 0
    return 0 if passed and clean else 1


if __name__ == "__main__":
    sys.exit(main())
