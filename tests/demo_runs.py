"""Run docs/examples/demo-video/make_demo.py in a stated environment, for the tests that need one."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

MAKE_DEMO = Path(__file__).parents[1] / "docs" / "examples" / "demo-video" / "make_demo.py"
FONT_NOTE_END = "ffmpeg's drawtext chooses the font through fontconfig (pass --font to choose one)"
# What make_demo prints on stderr where it names no font file and fc-match is not on PATH.
NO_FC_MATCH_NOTE = f"make_demo: fc-match not found; {FONT_NOTE_END}"


def link_only_ffmpeg(directory: Path, *also: str) -> Path:
    """Links to ffmpeg, ffprobe and each installed tool in `also`; bash too when one is a wrapper script."""
    directory.mkdir()
    linked = []
    for name in ("ffmpeg", "ffprobe", *also):
        found = shutil.which(name)
        if found:
            (directory / name).symlink_to(found)
            linked.append(directory / name)

    def starts_with_shebang(path: Path) -> bool:
        with path.resolve().open("rb") as handle:
            return handle.read(2) == b"#!"

    # A tool that is a shell script (a wrapper around a relocated install) needs its interpreter.
    if any(starts_with_shebang(p) for p in linked):
        (directory / "bash").symlink_to(shutil.which("bash") or "bash")
    return directory


def run_make_demo_naming_no_font(
    tmp_path: Path, *args: str | Path, timeout: int = 600
) -> subprocess.CompletedProcess[str]:
    """Run make_demo where it names no font file, on any machine.

    PATH holds only ffmpeg and ffprobe (no fc-match), and FONT_CANDIDATES is emptied so the run does not
    depend on where this machine keeps DejaVu; ffmpeg's fontconfig then picks the font and make_demo says so.
    """
    tools = link_only_ffmpeg(tmp_path / "only-ffmpeg")
    code = (
        f"import sys; sys.path.insert(0, {str(MAKE_DEMO.parent)!r}); import make_demo; "
        f"make_demo.FONT_CANDIDATES = (); sys.exit(make_demo.main())"
    )
    return subprocess.run(
        [sys.executable, "-c", code, *map(str, args)],
        capture_output=True,
        text=True,
        cwd=tmp_path,
        env={**os.environ, "PATH": str(tools)},
        timeout=timeout,
        check=False,
    )


def list_error_lines(stderr: str) -> list[str]:
    """stderr's lines without the font note, which is not an error."""
    return [line for line in stderr.splitlines() if line and not line.endswith(FONT_NOTE_END)]
