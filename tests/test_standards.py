"""Standards packs: loading, layering, disabling, and what each judge is told."""

import json
import tomllib
from pathlib import Path

import pytest
from review_loop import prompts, standards
from review_loop.cli import main
from review_loop.config import JUDGES, load_config

PACKS = Path(__file__).parent / "packs"


def list_rule_keys(h):
    return [
        r.key for r in standards.resolve_standards(load_config(h.root), builtin_dir=PACKS).rules
    ]


def write_user_config(tmp_path, text):
    path = tmp_path / "home" / "config" / "review-loop"
    path.mkdir(parents=True, exist_ok=True)
    (path / "config.toml").write_text(text)


def write_repo_config(h, text):
    h.write(".review-loop/config.toml", text)


def test_builtin_pack_loads_by_name(h):
    write_repo_config(h, '[standards]\npacks = ["tiny"]\n')
    # built-in layer asks for "default" (not shipped in the test dir): a warning, not an error
    resolved = standards.resolve_standards(load_config(h.root), builtin_dir=PACKS)
    assert [r.key for r in resolved.rules] == ["T-001@1", "T-002@1"]
    assert any("pack not found: default" in w for w in resolved.warnings)


def test_user_and_repo_layers_merge_in_order(h, tmp_path):
    write_user_config(tmp_path, '[standards]\npacks = ["tiny"]\n')
    write_repo_config(h, '[[standards.rule]]\nid = "R-1"\nlevel = "MUST"\ntext = "Be tidy."\n')
    assert list_rule_keys(h) == ["T-001@1", "T-002@1", "R-1@1"]


def test_later_layer_wins_for_the_same_id_and_warns_on_older_version(h, tmp_path):
    write_user_config(
        tmp_path,
        '[standards]\npacks = ["tiny"]\n'
        '[[standards.rule]]\nid = "T-002"\nversion = 2\nlevel = "MUST"\ntext = "Newer."\n',
    )
    write_repo_config(
        h,
        '[[standards.rule]]\nid = "T-001"\nversion = 2\nlevel = "SHOULD"\ntitle = "Mine"\ntext = "Mine."\n'
        '[[standards.rule]]\nid = "T-002"\nversion = 1\nlevel = "MUST"\ntext = "Older."\n',
    )
    resolved = standards.resolve_standards(load_config(h.root), builtin_dir=PACKS)
    by_id = {r.id: r for r in resolved.rules}
    assert by_id["T-001"].key == "T-001@2" and by_id["T-001"].level == "SHOULD"
    assert by_id["T-002"].version == 1 and any("older than 2" in w for w in resolved.warnings)


def test_extend_false_replaces_the_inherited_packs(h, tmp_path):
    write_user_config(tmp_path, '[standards]\npacks = ["tiny"]\n')
    write_repo_config(
        h,
        '[standards]\nextend = false\n[[standards.rule]]\nid = "R-1"\nlevel = "MUST"\ntext = "x"\n',
    )
    assert list_rule_keys(h) == ["R-1@1"]


def test_empty_packs_with_extend_false_is_no_standards(h):
    write_repo_config(h, "[standards]\nextend = false\npacks = []\n")
    assert list_rule_keys(h) == []


def test_disable_by_id_and_by_id_at_version(h):
    write_repo_config(h, '[standards]\npacks = ["tiny"]\ndisable = ["T-001"]\n')
    assert list_rule_keys(h) == ["T-002@1"]
    write_repo_config(h, '[standards]\npacks = ["tiny"]\ndisable = ["T-001@2", "T-002@1"]\n')
    assert list_rule_keys(h) == ["T-001@1"]  # T-001@2 names a different version


def test_pack_paths_are_relative_to_the_config_file(h):
    h.write(".review-loop/mine.toml", '[[rule]]\nid = "M-1"\nlevel = "MUST"\ntext = "mine"\n')
    write_repo_config(h, '[standards]\nextend = false\npacks = ["mine.toml"]\n')
    assert list_rule_keys(h) == ["M-1@1"]


def test_factory_markdown_file_loads_unchanged(h):
    h.write(".review-loop/eng.md", (PACKS / "factory.md").read_text())
    write_repo_config(h, '[standards]\nextend = false\npacks = ["eng.md"]\n')
    resolved = standards.resolve_standards(load_config(h.root), builtin_dir=PACKS)
    by_id = {r.id: r for r in resolved.rules}
    assert (by_id["ENG-001"].key, by_id["ENG-001"].level) == ("ENG-001@1", "SHOULD")
    assert (by_id["ENG-004"].key, by_id["ENG-004"].level) == ("ENG-004@2", "MUST")
    assert by_id["ENG-004"].why == "Fake green." and by_id["ENG-004"].check == "Look at the diff."
    assert (
        by_id["ENG-004"].text.startswith("Write a failing test")
        and "Enforced" not in by_id["ENG-004"].text
    )


def test_malformed_rule_is_an_error(h):
    write_repo_config(h, '[[standards.rule]]\nid = "X"\nlevel = "MAYBE"\ntext = "x"\n')
    with pytest.raises(standards.StandardsError, match="level must be MUST or SHOULD"):
        standards.resolve_standards(load_config(h.root), builtin_dir=PACKS)


def test_judge_prompts_contain_exactly_the_active_set(h):
    write_repo_config(
        h, '[standards]\nextend = false\npacks = ["' + str(PACKS / "tiny.toml") + '"]\n'
    )
    h.pin()
    h.review()
    by_judge = {c["judge"]: c["prompt"] for c in h.read_calls()}
    craft = by_judge["craft"]
    assert "T-001@1 MUST" in craft and "T-002@1 SHOULD" in craft
    for judge in ("correctness", "completeness"):
        assert "T-001@1 MUST" in by_judge[judge]
        assert "T-002" not in by_judge[judge] and "Prefer short functions" not in by_judge[judge]


def test_one_custom_rule_replaces_every_default_rule_in_the_prompts(h):
    default_pack = PACKS.parent.parent / "skills/review-loop/references/standards/default.toml"
    default_ids = [rule["id"] for rule in tomllib.loads(default_pack.read_text())["rule"]]
    write_repo_config(
        h,
        '[standards]\nextend = false\n[[standards.rule]]\nid = "ZZ-901"\nversion = 4\n'
        'level = "MUST"\ntitle = "Custom only"\ntext = "The one rule."\n',
    )
    h.pin()
    h.review()
    assert len(h.read_calls()) == 3
    for call in h.read_calls():
        assert "ZZ-901@4 MUST" in call["prompt"], call["judge"]
        leaked = [rule_id for rule_id in default_ids if rule_id in call["prompt"]]
        assert leaked == [], call["judge"]


def test_disabled_rule_is_absent_from_every_prompt(h):
    write_repo_config(
        h,
        '[standards]\nextend = false\npacks = ["'
        + str(PACKS / "tiny.toml")
        + '"]\ndisable = ["T-001"]\n',
    )
    h.pin()
    h.review()
    for call in h.read_calls():
        assert "T-001" not in call["prompt"]
    assert "T-002@1 SHOULD" in next(c for c in h.read_calls() if c["judge"] == "craft")["prompt"]


def test_no_standards_means_no_standards_section(h):
    h.pin()
    h.review()
    assert all("Applicable standards" not in c["prompt"] for c in h.read_calls())


def test_finding_format_differs_for_craft():
    assert "Criteria walk" in prompts.render_finding_format("correctness")
    assert "Criteria walk" not in prompts.render_finding_format("craft")
    assert (
        "Style/design opinions without failing checks are advisory"
        in prompts.render_finding_format("craft")
    )


def test_standards_command_prints_the_resolved_set(h, capsys):
    write_repo_config(
        h, '[standards]\nextend = false\npacks = ["' + str(PACKS / "tiny.toml") + '"]\n'
    )
    assert main(["standards", "--repo", str(h.root)]) == 0
    lines = capsys.readouterr().out.strip().splitlines()
    assert lines[0] == f"T-001@1 MUST No secrets in code ({PACKS / 'tiny.toml'})"
    assert lines[1].startswith("T-002@1 SHOULD Prefer short functions")
    main(["standards", "--json", "--repo", str(h.root)])
    assert [r["key"] for r in json.loads(capsys.readouterr().out)] == ["T-001@1", "T-002@1"]


def test_directory_pack_lists_markdown_rule_ids(h):
    # A factory-style standards directory: its *.md and *.toml files, not its subdirectories or other files.
    write_repo_config(
        h, '[standards]\nextend = false\npacks = ["' + str(PACKS / "factory-dir") + '"]\n'
    )
    assert list_rule_keys(h) == ["ENG-001@1", "ENG-004@2", "SEC-001@1"]


def test_missing_pack_in_a_config_file_is_an_error(h):
    write_repo_config(h, '[standards]\nextend = false\npacks = ["nowhere.toml"]\n')
    with pytest.raises(standards.StandardsError, match="nowhere.toml not found"):
        list_rule_keys(h)


def test_every_known_judge_has_a_prompt_template():
    # config.JUDGES is what `[review] judges` is validated against; a name without a template would pass
    # validation and then fail every review.
    for judge in JUDGES:
        assert (prompts.JUDGES_DIR / f"{judge}.md").is_file(), judge


GOOD = 'level = "MUST"\ntext = "Every migration ships a down step."\n'


def build_pack_toml(*rules, head=""):
    return head + "".join(f"[[rule]]\n{r}\n" for r in rules)


BAD_RULES = {
    "empty id": ('id = ""\n' + GOOD, "id ''"),
    "int id": ("id = 5\n" + GOOD, "id 5"),
    "space in id": ('id = "T 1"\n' + GOOD, "id 'T 1'"),
    "at in id": ('id = "X@1"\n' + GOOD, "put the version in `version`"),
    "negative version": ('id = "T1"\nversion = -2\n' + GOOD, "version must be an integer"),
    "zero version": ('id = "T1"\nversion = 0\n' + GOOD, "version must be an integer"),
    "bool version": ('id = "T1"\nversion = true\n' + GOOD, "version must be an integer"),
    "list title": ('id = "T1"\ntitle = ["a"]\n' + GOOD, "title must be a string"),
    "int why": ('id = "T1"\nwhy = 3\n' + GOOD, "why must be a string"),
    "int check": ('id = "T1"\ncheck = 3\n' + GOOD, "check must be a string"),
    "int text": ('id = "T1"\nlevel = "MUST"\ntext = 3\n', "text must be a string"),
    "empty text": ('id = "T1"\nlevel = "MUST"\ntext = " "\n', "text is empty"),
    "unknown key": ('id = "T1"\nlevl = "MUST"\n' + GOOD, "unknown key levl"),
    "missing id": (GOOD, "missing id"),
    "bad level": ('id = "T1"\nlevel = "MAYBE"\ntext = "x"\n', "level must be MUST or SHOULD"),
}


@pytest.mark.parametrize(("rule", "expected"), BAD_RULES.values(), ids=BAD_RULES)
def test_a_malformed_pack_rule_is_an_error_naming_file_and_rule(h, rule, expected):
    h.write(".review-loop/team.toml", build_pack_toml(rule))
    write_repo_config(h, '[standards]\nextend = false\npacks = ["team.toml"]\n')
    with pytest.raises(standards.StandardsError, match="team.toml") as caught:
        list_rule_keys(h)
    assert expected in str(caught.value)
    if 'id = "' in rule and 'id = ""' not in rule:
        assert "rule " + rule.split('id = "')[1].split('"')[0] in str(caught.value)


@pytest.mark.parametrize(("rule", "expected"), BAD_RULES.values(), ids=BAD_RULES)
def test_a_malformed_inline_rule_is_an_error_naming_file_and_rule(h, rule, expected):
    write_repo_config(h, "[[standards.rule]]\n" + rule)
    with pytest.raises(standards.StandardsError, match="config.toml") as caught:
        list_rule_keys(h)
    assert expected in str(caught.value)


MARKDOWN_BAD = {
    "version 0": ("## T1@0 MUST\nText.\n", "version must be an integer"),
    "empty text": ("## T1 MUST\n", "text is empty"),
    "duplicate id": ("## T1 MUST\nA.\n\n## T1 SHOULD\nB.\n", "defined twice"),
}


@pytest.mark.parametrize(("markdown", "expected"), MARKDOWN_BAD.values(), ids=MARKDOWN_BAD)
def test_a_malformed_markdown_rule_is_an_error_naming_file_and_rule(h, markdown, expected):
    h.write(".review-loop/team.md", markdown)
    write_repo_config(h, '[standards]\nextend = false\npacks = ["team.md"]\n')
    with pytest.raises(standards.StandardsError, match="team.md: rule T1") as caught:
        list_rule_keys(h)
    assert expected in str(caught.value)


def test_a_misspelled_table_or_pack_key_is_an_error(h):
    write_repo_config(h, '[standards]\nextend = false\npacks = ["team.toml"]\n')
    h.write(".review-loop/team.toml", '[[rules]]\nid = "T1"\n' + GOOD)
    with pytest.raises(standards.StandardsError, match=r"team.toml: unknown key rules"):
        list_rule_keys(h)


@pytest.mark.parametrize("where", ["pack", "inline"])
def test_a_duplicate_id_in_one_file_is_an_error(h, where):
    rules = ['id = "T1"\nlevel = "MUST"\ntext = "a"', 'id = "T1"\nlevel = "SHOULD"\ntext = "b"']
    if where == "pack":
        h.write(".review-loop/team.toml", build_pack_toml(*rules))
        write_repo_config(h, '[standards]\nextend = false\npacks = ["team.toml"]\n')
    else:
        write_repo_config(h, "".join(f"[[standards.rule]]\n{r}\n" for r in rules))
    with pytest.raises(standards.StandardsError, match="rule T1 is defined twice"):
        list_rule_keys(h)


def test_an_id_with_a_version_suffix_is_an_error_and_the_bare_id_can_be_disabled(h):
    h.write(".review-loop/team.toml", build_pack_toml('id = "TEAM-001@1"\n' + GOOD))
    write_repo_config(
        h,
        '[standards]\npacks = ["team.toml"]\nextend = false\ndisable = ["TEAM-001"]\n',
    )
    with pytest.raises(standards.StandardsError, match="TEAM-001@1.*put the version in `version`"):
        list_rule_keys(h)
    h.write(".review-loop/team.toml", build_pack_toml('id = "TEAM-001"\n' + GOOD))
    assert list_rule_keys(h) == []


@pytest.mark.parametrize("entry", ["", "T 1", "T1@", "T1@x", "T1@1@1"])
def test_a_malformed_disable_entry_is_an_error(h, entry):
    write_repo_config(h, f'[standards]\ndisable = ["{entry}"]\n')
    with pytest.raises(standards.StandardsError, match="config.toml.*disable.*ID@version"):
        list_rule_keys(h)


def test_a_disable_entry_matching_nothing_is_a_warning(h):
    write_repo_config(
        h, '[standards]\npacks = ["tiny"]\nextend = false\ndisable = ["T-001", "NOPE", "T-002@9"]\n'
    )
    resolved = standards.resolve_standards(load_config(h.root), builtin_dir=PACKS)
    assert [r.key for r in resolved.rules] == ["T-002@1"]
    assert [w for w in resolved.warnings if "matches no rule" in w] == [
        f"{h.root / '.review-loop/config.toml'}: [standards] disable: NOPE matches no rule",
        f"{h.root / '.review-loop/config.toml'}: [standards] disable: T-002@9 matches no rule",
    ]


def test_standards_command_prints_the_unmatched_disable_warning_on_stderr(h, capsys):
    h.write(".review-loop/team.toml", build_pack_toml('id = "T1"\n' + GOOD))
    write_repo_config(h, '[standards]\npacks = ["team.toml"]\ndisable = ["NOPE"]\n')
    assert main(["standards", "--repo", str(h.root)]) == 0
    assert "NOPE matches no rule" in capsys.readouterr().err
