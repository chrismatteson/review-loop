"""The optional brand-baseline, demo and media packs load with exactly the expected rules."""

import re
import sys
from pathlib import Path

import pytest
from review_loop.standards import Rule, load_pack

STANDARDS = Path(__file__).parents[1] / "skills" / "review-loop" / "references" / "standards"
sys.path.insert(0, str(Path(__file__).parents[1] / "skills" / "review-loop" / "scripts" / "checks"))
import media_check  # noqa: E402 -- the manifest keys are defined there, once

# Hard-coded from the workspace standards so the test needs nothing outside this directory.
EXPECTED = {
    "brand-baseline": {
        "BR-001": "MUST",
        "BR-002": "SHOULD",
        "BR-003": "MUST",
        "BR-004": "SHOULD",
        "BR-005": "MUST",
        "BR-006": "SHOULD",
        "BR-007": "MUST",
        "BR-008": "MUST",
        "BR-009": "MUST",
        "BR-010": "SHOULD",
    },
    "demo": {
        "DEMO-001": "MUST",
        "DEMO-002": "MUST",
        "DEMO-003": "MUST",
        "DEMO-004": "MUST",
        "DEMO-005": "SHOULD",
        "DEMO-006": "MUST",
        "DEMO-007": "MUST",
        "DEMO-008": "MUST",
        "DEMO-009": "MUST",
    },
    "media": {f"MEDIA-00{n}": "MUST" for n in range(1, 6)},
}


def load_rules(name: str) -> list[Rule]:
    path = STANDARDS / f"{name}.toml"
    return load_pack(path.read_text(encoding="utf-8"), path)


def strip_comments(name: str) -> str:
    text = (STANDARDS / f"{name}.toml").read_text(encoding="utf-8")
    return "\n".join(line for line in text.splitlines() if not line.lstrip().startswith("#"))


@pytest.mark.parametrize("name", sorted(EXPECTED))
def test_pack_has_exactly_the_expected_rules(name: str) -> None:
    rules = load_rules(name)
    assert {r.id: r.level for r in rules} == EXPECTED[name]
    assert len(rules) == len(EXPECTED[name])
    assert all(r.why and r.check and r.version == 1 for r in rules)


def test_media_003_keeps_the_loudness_numbers() -> None:
    rule = next(r for r in load_rules("media") if r.id == "MEDIA-003")
    for needle in ("-16 LUFS", "-1.5 dBTP", "3 LU", "media_normalise.py"):
        assert needle in rule.text


@pytest.mark.parametrize("name", sorted(EXPECTED))
def test_no_source_branding_outside_comments(name: str) -> None:
    body = strip_comments(name)
    assert not re.search(r"union|flyte|#FCB51D", body, re.IGNORECASE)


ALL_PACKS = ["ux", "terraform", "brand-baseline", "demo", "media"]


@pytest.mark.parametrize("name", ALL_PACKS)
def test_pack_text_has_no_source_mechanics(name: str) -> None:
    body = strip_comments(name)
    assert not re.search(r"union|flyte|factory|attach\(\)|BRIEF\.md", body, re.IGNORECASE)


@pytest.mark.parametrize("name", ALL_PACKS)
def test_console_appears_only_in_ux_004(name: str) -> None:
    mentions = [
        r.id
        for r in load_rules(name)
        if re.search("console", f"{r.title} {r.text} {r.why} {r.check}", re.IGNORECASE)
    ]
    assert mentions == (["UX-004"] if name == "ux" else [])


def test_media_005_check_leaves_the_brand_file_to_be_found_automatically() -> None:
    rule = next(r for r in load_rules("media") if r.id == "MEDIA-005")
    assert "--brand" not in rule.check
    assert "found automatically" in rule.check


def test_media_002_names_every_manifest_key() -> None:
    rule = next(r for r in load_rules("media") if r.id == "MEDIA-002")
    for key in media_check.MANIFEST_FIELDS:
        assert key in rule.text and key in rule.check, key
    for word in ("slide", "voiceover", "relative to the directory holding the video"):
        assert word in rule.text, word


def test_media_003_check_names_each_case_and_never_passes_not_run() -> None:
    rule = next(r for r in load_rules("media") if r.id == "MEDIA-003")
    for needle in ("audio-silent", "not applicable", "music", "`not run:`"):
        assert needle in rule.check, needle


def test_header_says_not_run_is_never_a_pass() -> None:
    header = "\n".join(
        line
        for line in (STANDARDS / "media.toml").read_text(encoding="utf-8").splitlines()
        if line.startswith("#")
    )
    assert "Exit 127 and any `not run:` SKIP are never a pass" in header


def test_every_number_media_check_enforces_is_stated_in_a_rule() -> None:
    """A bar the check enforces but no rule states cannot be met by someone who reads only the rules."""
    rules = {r.id: f"{r.text} {r.check}" for r in load_rules("media")}
    share = f"{media_check.BLACK_PICTURE_SHARE * 100:g}%"
    content = f"{media_check.MIN_CONTENT_SHARE * 100:g}%"
    wanted = {
        "MEDIA-001": [
            f"{media_check.MIN_BYTES // 1024} KB",
            f"{media_check.MIN_SECONDS:g} s",
            "exactly one video stream",
            "at most one audio stream",
        ],
        "MEDIA-003": [
            f"{media_check.TARGET_LUFS:g} LUFS",
            f"{media_check.MAX_TRUE_PEAK:g} dBTP",
            f"{media_check.LUFS_TOLERANCE:g} LU",
            f"{media_check.MAX_LINE_SPREAD:g} LU",
            "caption tracks",
        ],
        "MEDIA-005": [
            f"{media_check.MIN_SHORT_SIDE} px",
            f"{media_check.MIN_BLACK_SECONDS:g} s",
            share,
            content,
            f"{media_check.DEFAULT_MAX_FREEZE:g} s",
            "--max-freeze",
            f"{media_check.FRAME_OFFSET:g} s",
        ],
    }
    for rule_id, needles in wanted.items():
        for needle in needles:
            assert needle in rules[rule_id], f"{rule_id} does not state {needle}"
