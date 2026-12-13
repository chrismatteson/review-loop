"""Every shipped standards pack: valid, off by default, composable, and free of factory wording.

The packs are found by glob, so a pack added later is covered without editing this file.
"""

import json
import re
import shlex
import subprocess
import sys
import tomllib
from pathlib import Path

import pytest
from review_loop import standards
from review_loop.config import load_config
from test_media_check import make_tone, make_video, require_ffmpeg

PACK_DIR = Path(__file__).parents[1] / "skills" / "review-loop" / "references" / "standards"
PACK_FILES = sorted(PACK_DIR.glob("*.toml"))
OPTIONAL_FILES = [p for p in PACK_FILES if p.stem != "default"]
FACTORY_WORDS = re.compile(r"Union|Flyte|agent factory", re.IGNORECASE)

TERRAFORM_LEVELS = {
    "TF-001": "MUST",
    "TF-002": "MUST",
    "TF-003": "MUST",
    "TF-004": "SHOULD",
    "TF-005": "MUST",
    "TF-006": "MUST",
    "TF-007": "MUST",
    "TF-008": "SHOULD",
    "TF-009": "MUST",
    "TF-010": "MUST",
    "TF-011": "MUST",
    "TF-012": "MUST",
}


def load_rules(path: Path) -> list[standards.Rule]:
    return standards.load_pack(path.read_text(encoding="utf-8"), path)


def resolve(tmp_path, config_toml):
    """Resolve the standards of a bare directory holding `config_toml` as its repo config."""
    (tmp_path / ".review-loop").mkdir(exist_ok=True)
    (tmp_path / ".review-loop" / "config.toml").write_text(config_toml)
    return standards.resolve_standards(load_config(tmp_path))


def test_the_default_pack_and_the_optional_packs_are_found():
    assert PACK_DIR / "default.toml" in PACK_FILES
    assert PACK_DIR / "terraform.toml" in OPTIONAL_FILES


@pytest.mark.parametrize("path", PACK_FILES, ids=lambda p: p.stem)
def test_pack_validates_and_every_rule_says_why_and_how_to_check(path):
    data = tomllib.loads(path.read_text(encoding="utf-8"))
    assert data["pack"] == path.stem
    rules = load_rules(path)
    assert rules
    assert len({r.id for r in rules}) == len(rules)
    for rule in rules:
        assert rule.why.strip(), f"{rule.id} has no why"
        assert rule.check.strip(), f"{rule.id} has no check"


def test_with_no_config_only_the_default_pack_applies(tmp_path):
    resolved = standards.resolve_standards(load_config(tmp_path))
    default = load_rules(PACK_DIR / "default.toml")
    assert resolved.warnings == []
    assert [r.key for r in resolved.rules] == [r.key for r in default]


def test_all_shipped_packs_and_a_user_pack_compose_without_clashes(tmp_path):
    user_pack = tmp_path / "mine.toml"
    user_pack.write_text('[[rule]]\nid = "MINE-001"\nlevel = "MUST"\ntext = "Be kind."\n')
    names = ", ".join(f'"{p.stem}"' for p in PACK_FILES)
    resolved = resolve(tmp_path, f'[standards]\npacks = [{names}, "{user_pack}"]\n')
    assert resolved.warnings == []
    shipped_ids = [r.id for p in PACK_FILES for r in load_rules(p)]
    # The same ID in two packs would silently override, not warn: compare the packs themselves.
    assert len(shipped_ids) == len(set(shipped_ids)), "a rule ID appears in two shipped packs"
    assert {*shipped_ids, "MINE-001"} == {r.id for r in resolved.rules}


def test_disabling_a_terraform_rule_removes_it(tmp_path):
    resolved = resolve(tmp_path, '[standards]\npacks = ["terraform"]\ndisable = ["TF-003"]\n')
    ids = {r.id for r in resolved.rules}
    assert "TF-003" not in ids and "TF-002" in ids
    assert resolved.warnings == []


@pytest.mark.parametrize("path", OPTIONAL_FILES, ids=lambda p: p.stem)
def test_disabling_the_first_rule_of_an_optional_pack_removes_it(tmp_path, path):
    first = load_rules(path)[0].id
    enabled = resolve(tmp_path, f'[standards]\npacks = ["{path.stem}"]\n')
    assert first in {r.id for r in enabled.rules}
    disabled = resolve(tmp_path, f'[standards]\npacks = ["{path.stem}"]\ndisable = ["{first}"]\n')
    assert first not in {r.id for r in disabled.rules}
    assert disabled.warnings == []


@pytest.mark.parametrize("path", OPTIONAL_FILES, ids=lambda p: p.stem)
def test_optional_pack_header_names_its_source_and_its_rewordings(path):
    comments = [line for line in path.read_text(encoding="utf-8").splitlines() if line[:1] == "#"]
    # Convention: `# Derived from <source> ...` and `# Reworded: <rule IDs and what changed>` or
    # `# Reworded: none`, both before the first rule.
    assert any(line.startswith("# Derived from ") for line in comments), f"{path.name}: no source"
    assert any(line.startswith("# Reworded:") for line in comments), f"{path.name}: no Reworded"


@pytest.mark.parametrize("path", OPTIONAL_FILES, ids=lambda p: p.stem)
def test_optional_pack_text_does_not_mention_the_factory(path):
    code = [
        line
        for line in path.read_text(encoding="utf-8").splitlines()
        if not line.lstrip().startswith("#")
    ]
    assert not FACTORY_WORDS.findall("\n".join(code))


def test_terraform_pack_has_exactly_the_expected_rules():
    rules = load_rules(PACK_DIR / "terraform.toml")
    assert {r.id: r.level for r in rules} == TERRAFORM_LEVELS
    assert {r.version for r in rules} == {1}


def test_terraform_pack_names_its_tools_and_ships_the_tflint_config():
    checks = {r.id: r.check for r in load_rules(PACK_DIR / "terraform.toml")}
    assert "tflint" in checks["TF-002"] and "tflint.hcl" in checks["TF-002"]
    assert "terraform fmt" in checks["TF-012"]
    assert (PACK_DIR.parent / "configs" / "tflint.hcl").is_file()


def test_every_shipped_pack_and_a_user_pack_compose_with_one_rule_disabled(tmp_path):
    user_pack = tmp_path / "mine.toml"
    user_pack.write_text('[[rule]]\nid = "MINE-001"\nlevel = "MUST"\ntext = "Be kind."\n')
    names = ", ".join(f'"{p.stem}"' for p in PACK_FILES)
    resolved = resolve(
        tmp_path, f'[standards]\npacks = [{names}, "{user_pack}"]\ndisable = ["MEDIA-003"]\n'
    )
    everything = {r.id for p in PACK_FILES for r in load_rules(p)} | {"MINE-001"}
    assert "MEDIA-003" in everything
    assert {r.id for r in resolved.rules} == everything - {"MEDIA-003"}
    assert resolved.warnings == []


HEADER_ITEMS = {
    "source and licence": r"^# Derived from .*Apache-2\.0",
    "how to enable": r"packs = \[",
    "reworded": r"^# Reworded:",
    "new": r"^# New\b",
    "dropped": r"^# Dropped:",
    "tools": r"^# (Needs|Checks)\b",
}


@pytest.mark.parametrize("path", OPTIONAL_FILES, ids=lambda p: p.stem)
def test_optional_pack_header_carries_all_six_items(path):
    header = "\n".join(
        line
        for line in path.read_text(encoding="utf-8").split("\n[[rule]]")[0].splitlines()
        if line[:1] == "#"
    )
    missing = [item for item, regex in HEADER_ITEMS.items() if not re.search(regex, header, re.M)]
    assert not missing, f"{path.name} header lacks: {', '.join(missing)}"


SKILL_DIR = PACK_DIR.parents[1]
CHECK_COMMAND = re.compile(r"`(python3 <skill>/scripts/checks/[^`]*)`")
PACK_COMMANDS = [
    (rule.id, command)
    for path in OPTIONAL_FILES
    for rule in load_rules(path)
    for command in CHECK_COMMAND.findall(rule.check) + CHECK_COMMAND.findall(rule.text)
]


@pytest.fixture(scope="module")
def scratch_repo(tmp_path_factory):
    """A repository with no .review-loop directory and a finished demo video with its manifest."""
    require_ffmpeg()
    repo = tmp_path_factory.mktemp("scratch")
    voice = make_tone(repo / "01.wav", -16.0)
    (repo / "assets" / "slides").mkdir(parents=True)
    (repo / "assets" / "audio").mkdir()
    (repo / "assets" / "slides" / "01.png").write_bytes(b"a picture")
    voice.rename(repo / "assets" / "audio" / "01.wav")
    manifest = {
        "voice": {"source": "user"},
        "sections": [{"slide": "assets/slides/01.png", "voiceover": "assets/audio/01.wav"}],
    }
    (repo / "assets" / "manifest.json").write_text(json.dumps(manifest))
    make_video(repo / "demo.mp4", make_tone(repo / "narration.wav", -16.0))
    return repo


def test_the_pack_commands_were_found():
    scripts = {re.findall(r"checks/(\w+)\.py", c)[0] for _, c in PACK_COMMANDS}
    assert scripts == {
        "brand_check",
        "media_check",
        "media_normalise",
        "ux_audience",
        "ux_cli",
        "ux_reading_level",
        "ux_render",
        "ux_walkthrough",
    }


@pytest.mark.parametrize(
    ("rule_id", "command"), PACK_COMMANDS, ids=[f"{r}-{c.split('/')[-1]}" for r, c in PACK_COMMANDS]
)
def test_every_pack_command_runs_in_a_repository_with_no_review_loop_directory(
    scratch_repo, rule_id, command
):
    words = shlex.split(command.replace("<skill>", str(SKILL_DIR)).replace("<name>", "demo"))
    assert words[0] == "python3"
    done = subprocess.run(
        [sys.executable, *words[1:]],
        capture_output=True,
        text=True,
        cwd=scratch_repo,
        timeout=300,
        check=False,
    )
    assert done.returncode == 0, f"{rule_id}: {command}\n{done.stdout}{done.stderr}"
    assert "Traceback" not in done.stderr
    assert not (scratch_repo / ".review-loop").exists()
