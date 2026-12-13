"""The optional ux pack and its portable check scripts, run as real processes on small fixture projects."""

import json
import os
import signal
import socket
import subprocess
import sys
import time
from pathlib import Path

import pytest
from review_loop.cli import main

SKILL = Path(__file__).parents[1] / "skills" / "review-loop"
CHECKS = SKILL / "scripts" / "checks"
SCRIPTS = ["ux_audience", "ux_cli", "ux_reading_level", "ux_render", "ux_walkthrough"]

# Hard-coded from the workspace standards/ux.md so the test needs nothing outside this directory.
EXPECTED_LEVELS = {
    "UX-001": "MUST",
    "UX-002": "MUST",
    "UX-003": "MUST",
    "UX-004": "MUST",
    "UX-005": "MUST",
    "UX-006": "MUST",
    "UX-007": "MUST",
    "UX-008": "MUST",
    "UX-009": "MUST",
    "UX-010": "MUST",
    "UX-011": "MUST",
    "UX-012": "MUST",
    "UX-013": "MUST",
    "UX-014": "MUST",
    "UX-015": "MUST",
    "UX-016": "MUST",
    "UX-017": "SHOULD",
    "UX-018": "SHOULD",
    "UX-019": "SHOULD",
    "UX-020": "SHOULD",
    "UX-021": "MUST",
    "UX-022": "MUST",
}

AUDIENCE = """\
[audience]
users = "Engineers reading the weekly report"
age_band = "adult"
expertise = "expert"
reading_grade = {grade}
main_task = "Find the slowest endpoint"

[surfaces]
{surfaces}
"""
SIMPLE_TEXT = "The cat sat on the mat. It was a big red cat. The dog ran to the cat. " * 4
HARD_TEXT = (
    "Comprehensive organizational infrastructure necessitates multidimensional interoperability "
    "considerations notwithstanding administrative responsibilities and institutional "
    "accountability mechanisms throughout implementation. "
) * 8


def run_check(script, cwd, *args, path=None):
    env = None
    if path is not None:
        env = {**os.environ, "PATH": str(path)}
    return subprocess.run(
        [sys.executable, str(CHECKS / f"{script}.py"), *args],
        cwd=cwd,
        capture_output=True,
        text=True,
        env=env,
        timeout=60,
        check=False,
    )


@pytest.fixture
def project(tmp_path):
    root = tmp_path / "project"
    root.mkdir()
    return root


def write_product(
    root, grade=8, surfaces='text = ["README.md"]', where=".review-loop/product.toml"
):
    path = root / where
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(AUDIENCE.format(grade=grade, surfaces=surfaces))


def test_ux_pack_lists_all_rules(h, capsys):
    h.write(".review-loop/config.toml", '[standards]\npacks = ["default", "ux"]\n')
    assert main(["standards", "--json", "--repo", str(h.root)]) == 0
    rules = json.loads(capsys.readouterr().out)
    ux = {r["id"]: r["level"] for r in rules if r["id"].startswith("UX-")}
    assert ux == EXPECTED_LEVELS
    assert all(r["key"] == f"{r['id']}@1" for r in rules if r["id"].startswith("UX-"))


def test_ux_pack_is_not_in_the_default_set(h, capsys):
    assert main(["standards", "--json", "--repo", str(h.root)]) == 0
    assert "UX-001" not in capsys.readouterr().out


@pytest.mark.parametrize("script", SCRIPTS)
def test_every_script_prints_help(script, tmp_path):
    done = run_check(script, tmp_path, "--help")
    assert done.returncode == 0 and "--product" in done.stdout


def test_audience_passes_with_a_complete_product_file(project):
    write_product(project)
    (project / "README.md").write_text(SIMPLE_TEXT)
    done = run_check("ux_audience", project)
    assert done.returncode == 0 and done.stdout.startswith("PASS")


def test_audience_fails_naming_the_missing_field(project):
    write_product(project)
    path = project / ".review-loop/product.toml"
    path.write_text(path.read_text().replace('expertise = "expert"\n', ""))
    done = run_check("ux_audience", project)
    assert done.returncode == 1 and "audience.expertise: missing" in done.stdout


def test_audience_is_not_applicable_without_a_surface(project):
    (project / "notes.txt").write_text("nothing here")
    done = run_check("ux_audience", project)
    assert done.returncode == 0 and done.stdout.startswith("NOT APPLICABLE")


def test_product_file_lookup_order_and_override(project):
    write_product(project, where="product.toml")
    (project / "README.md").write_text(SIMPLE_TEXT)
    assert run_check("ux_audience", project).returncode == 0
    # .review-loop/product.toml wins over the root file, and --product wins over both.
    (project / ".review-loop").mkdir()
    (project / ".review-loop/product.toml").write_text("[audience]\n")
    assert run_check("ux_audience", project).returncode == 1
    assert run_check("ux_audience", project, "--product", "product.toml").returncode == 0
    missing = run_check("ux_audience", project, "--product", "nowhere.toml")
    assert missing.returncode == 1 and "nowhere.toml" in missing.stdout


def test_cli_passes_for_a_well_behaved_tool(project):
    (project / "tool.py").write_text(
        "import argparse\n"
        "p = argparse.ArgumentParser(prog='tool')\n"
        "p.add_argument('--name', default='x')\n"
        "p.parse_args()\n"
        "print('hello')\n"
    )
    write_product(
        project, surfaces='cli = "python3 tool.py"\ncli_invalid = ["--bogus"]\ncli_main = []'
    )
    done = run_check("ux_cli", project)
    assert done.returncode == 0 and done.stdout.startswith("PASS")


def test_cli_fails_on_escape_codes_in_piped_output(project):
    (project / "tool.py").write_text(
        "import sys\n"
        "if '--help' in sys.argv:\n"
        "    print('usage: tool [--name X]')\n"
        "elif len(sys.argv) > 1:\n"
        "    sys.exit('tool: bad argument, see --help')\n"
        "else:\n"
        "    print('\\x1b[31mred\\x1b[0m')\n"
    )
    write_product(
        project, surfaces='cli = "python3 tool.py"\ncli_invalid = ["--bogus"]\ncli_main = []'
    )
    done = run_check("ux_cli", project)
    assert done.returncode == 1 and "escape code in piped output" in done.stdout


def test_walkthrough_passes_for_a_transcript_naming_the_task(project):
    write_product(project)
    (project / "README.md").write_text(SIMPLE_TEXT)
    evidence = project / "evidence"
    evidence.mkdir()
    (evidence / "WALKTHROUGH.md").write_text(
        "Task: find the slowest endpoint.\n\n```\n$ report --top 1\n/search 900ms\n```\n"
    )
    done = run_check("ux_walkthrough", project, "--evidence-dir", "evidence")
    assert done.returncode == 0 and done.stdout.startswith("PASS")


def test_walkthrough_fails_when_missing_or_without_evidence(project):
    write_product(project)
    (project / "README.md").write_text(SIMPLE_TEXT)
    missing = run_check("ux_walkthrough", project)
    assert missing.returncode == 1 and "WALKTHROUGH.md: missing" in missing.stdout
    (project / "ux-evidence").mkdir()
    (project / "ux-evidence/WALKTHROUGH.md").write_text("Find the slowest endpoint, then done.\n")
    bare = run_check("ux_walkthrough", project)
    assert bare.returncode == 1 and "no screenshot, terminal transcript" in bare.stdout


def test_reading_level_passes_simple_text_and_fails_hard_text(project):
    write_product(project, grade=3)
    (project / "README.md").write_text(SIMPLE_TEXT)
    assert run_check("ux_reading_level", project).returncode == 0
    (project / "README.md").write_text(HARD_TEXT)
    done = run_check("ux_reading_level", project)
    assert done.returncode == 1 and "FAIL" in done.stdout


def test_reading_level_is_not_applicable_for_very_short_text(project):
    write_product(project)
    (project / "README.md").write_text("Short.\n")
    done = run_check("ux_reading_level", project)
    assert done.returncode == 0 and done.stdout.startswith("NOT APPLICABLE")


@pytest.mark.parametrize("script", ["ux_render", "ux_reading_level"])
def test_pages_without_node_exit_127_with_the_install_command(script, project, tmp_path):
    (project / "index.html").write_text("<!doctype html><title>t</title><p>" + SIMPLE_TEXT + "</p>")
    write_product(project, surfaces='pages = ["index.html"]')
    no_tools = tmp_path / "empty-bin"
    no_tools.mkdir()
    done = run_check(script, project, path=no_tools)
    assert done.returncode == 127
    assert "node is not on PATH" in done.stdout and "npx playwright install chromium" in done.stdout


FAKE_NODE = Path(__file__).parent / "fakes" / "node.py"


@pytest.fixture
def fake_node_project(project, tmp_path):
    """A project with one declared page, a stub Playwright package and a fake `node` first on PATH."""
    (project / "index.html").write_text("<!doctype html><title>t</title><p>" + SIMPLE_TEXT + "</p>")
    (project / "node_modules" / "playwright").mkdir(parents=True)
    (project / "node_modules" / "playwright" / "package.json").write_text("{}")
    bin_dir = tmp_path / "fake-bin"
    bin_dir.mkdir()
    (bin_dir / "node").symlink_to(FAKE_NODE)
    path = f"{bin_dir}{os.pathsep}{os.environ['PATH']}"
    return project, path


def run_render(project, path, **env):
    return subprocess.run(
        [sys.executable, str(CHECKS / "ux_render.py")],
        cwd=project,
        capture_output=True,
        text=True,
        env={**os.environ, "PATH": path, **env},
        timeout=60,
        check=False,
    )


def test_render_passes_when_the_report_has_no_findings(fake_node_project):
    """Covers ux_render.py's own logic against a fake node; the real render is the evidence run in
    docs/evidence/real-tools/."""
    project, path = fake_node_project
    write_product(project, surfaces='pages = ["index.html"]')
    done = run_render(project, path)
    assert done.returncode == 0, done.stdout + done.stderr
    assert "ok    index.html@320x640" in done.stdout
    assert "PASS: 0 findings" in done.stdout


def test_render_fails_and_prints_a_contrast_finding(fake_node_project):
    """Covers ux_render.py's own logic against a fake node; the real render is the evidence run in
    docs/evidence/real-tools/."""
    project, path = fake_node_project
    write_product(project, surfaces='pages = ["index.html"]')
    done = run_render(project, path, FAKE_NODE_FINDING="contrast 1.2:1 is under 4.5:1")
    assert done.returncode == 1, done.stdout + done.stderr
    assert "[contrast] p.note: contrast 1.2:1 is under 4.5:1" in done.stdout
    assert "FAIL: 3 findings" in done.stdout


def list_pids_running(*needles):
    """Return the pids whose command line contains every needle (read from /proc)."""
    found = []
    for proc in Path("/proc").iterdir():
        if not proc.name.isdigit():
            continue
        try:
            cmdline = (proc / "cmdline").read_bytes().replace(b"\0", b" ").decode(errors="replace")
        except OSError:
            continue  # it exited while we looked
        if all(n in cmdline for n in needles):
            found.append(int(proc.name))
    return found


def is_port_open(port):
    with socket.socket() as sock:
        sock.settimeout(0.5)
        return sock.connect_ex(("127.0.0.1", port)) == 0


def wait_until(condition, seconds=30):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if condition():
            return True
        time.sleep(0.2)
    return False


def test_sigterm_stops_the_serve_command(fake_node_project, tmp_path):
    project, path = fake_node_project
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    url = f"http://127.0.0.1:{port}/"
    write_product(
        project,
        surfaces=(
            f'pages = ["{url}"]\n'
            f'serve = "python3 -m http.server {port} --bind 127.0.0.1"\n'
            f'ready = "{url}"'
        ),
    )
    node_pids = tmp_path / "node-pids"
    check = subprocess.Popen(
        [sys.executable, str(CHECKS / "ux_render.py")],
        cwd=project,
        env={**os.environ, "PATH": path, "FAKE_NODE_PIDS": str(node_pids)},
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        assert wait_until(lambda: is_port_open(port)), "the serve command never came up"
        assert wait_until(node_pids.exists), "the fake node never started rendering"
        fake_node = int(node_pids.read_text().split()[0])
        assert list_pids_running("http.server", str(port))
        check.send_signal(signal.SIGTERM)
        assert check.wait(timeout=30) != 0
        assert wait_until(lambda: not list_pids_running("http.server", str(port)), seconds=10), (
            "the serve command outlived ux_render.py"
        )
        assert wait_until(lambda: not Path(f"/proc/{fake_node}").exists(), seconds=10), (
            "the fake node outlived ux_render.py"
        )
    finally:
        if check.poll() is None:
            check.kill()
            check.wait()
        for pid in list_pids_running("http.server", str(port)):
            os.kill(pid, signal.SIGKILL)
