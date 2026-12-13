"""Browser evidence for the UX render check: render the fixture pages in real Chromium and show what it saw.

Runs `ux_render.py` for real on a clean page and on one with a low-contrast paragraph, prints each screenshot
it wrote and the console errors it found, and exits 0 only when the clean page passes and the contrast
failure is reported. Needs node and Playwright's Chromium (see the UX row of the README). Screenshots stay
in `ux-evidence/` under a temp directory, whose path is printed.

Run from the project root: `python3 tests/ux_render_evidence.py`.
"""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "skills/review-loop/scripts/checks/ux_render.py"
FIXTURES = ROOT / "docs/evidence/real-tools/fixtures"
PRODUCT = """\
[audience]
users = "Engineers reading a status page"
age_band = "adult"
expertise = "expert"
reading_grade = 8
main_task = "Read the status"

[surfaces]
pages = ["index.html"]
viewports = ["320x640", "1280x800"]
"""


def render_fixture(directory: Path, fixture: str) -> tuple[int, str, int]:
    """Render one fixture page in its own project and print the evidence; return exit, output, screenshots."""
    project = directory / Path(fixture).stem
    (project / ".review-loop").mkdir(parents=True)
    shutil.copy(FIXTURES / fixture, project / "index.html")
    (project / ".review-loop/product.toml").write_text(PRODUCT, encoding="utf-8")
    done = subprocess.run(
        [sys.executable, str(SCRIPT)],
        cwd=project,
        capture_output=True,
        text=True,
        timeout=280,
        check=False,
    )
    print(f"== {fixture}: exit {done.returncode}\n{done.stdout.strip()}\n{done.stderr.strip()}")
    shots = sorted((project / "ux-evidence").glob("*.png"))
    for shot in shots:
        print(f"screenshot: {shot} ({shot.stat().st_size} bytes)")
    report = project / "ux-evidence/report.json"
    if report.is_file():
        for result in json.loads(report.read_text(encoding="utf-8"))["results"]:
            console = [f["message"] for f in result["findings"] if f.get("kind") == "console"]
            print(f"console at {result['viewport']}: {'; '.join(console) or 'no errors'}")
    return done.returncode, done.stdout, len(shots)


def main() -> int:
    directory = Path(tempfile.mkdtemp(prefix="ux-render-evidence-"))
    print(f"evidence directory: {directory}")
    good, _, good_shots = render_fixture(directory, "pass.html")
    bad, output, bad_shots = render_fixture(directory, "fail.html")
    ok = good == 0 and bad == 1 and "[contrast]" in output and good_shots == bad_shots == 2
    print(
        "PASS"
        if ok
        else "FAIL: the clean page must pass and the low-contrast one must report its contrast finding"
    )
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
