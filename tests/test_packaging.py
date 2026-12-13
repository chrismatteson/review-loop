"""Packaging checks: skill frontmatter, host manifests, default standards pack, licence files."""

import json
import os
import re
import shutil
import subprocess
import sys
import tomllib
from pathlib import Path
from typing import Any

import pytest
from review_loop import NAME, __version__, install
from review_loop.install import HOOK_TIMEOUT

PKG = Path(__file__).resolve().parent.parent
SKILL_DIR = PKG / "skills" / "review-loop"
JSON_MANIFESTS = [
    ".claude-plugin/plugin.json",
    ".claude-plugin/marketplace.json",
    "hooks/hooks.json",
    "plugin.json",
    ".agents/plugins/marketplace.json",
]


def parse_frontmatter(text: str) -> tuple[dict[str, str], str]:
    """Parse the flat `key: value` frontmatter these skills use (no nesting)."""
    match = re.match(r"---\n(.*?)\n---\n(.*)", text, re.DOTALL)
    assert match, "SKILL.md must start with --- frontmatter ---"
    fields: dict[str, str] = {}
    for line in match.group(1).splitlines():
        key, sep, value = line.partition(":")
        assert sep and key == key.strip(), f"unsupported frontmatter line: {line!r}"
        fields[key] = value.strip()
    return fields, match.group(2)


def test_skill_frontmatter_follows_agent_skills_spec():
    fields, body = parse_frontmatter((SKILL_DIR / "SKILL.md").read_text())
    name = fields["name"]
    assert name == SKILL_DIR.name == "review-loop"
    assert len(name) <= 64
    assert re.fullmatch(r"[a-z0-9]+(-[a-z0-9]+)*", name)
    assert 1 <= len(fields["description"]) <= 1024
    assert "evidence" in fields["description"]
    assert 1 <= len(fields["compatibility"]) <= 500
    assert fields["license"] == "Apache-2.0"
    assert set(fields) <= {
        "name",
        "description",
        "license",
        "compatibility",
        "metadata",
    }
    assert len(body.splitlines()) < 200


def test_skill_references_exist():
    text = (SKILL_DIR / "SKILL.md").read_text()
    refs = set(re.findall(r"`(references/[\w./-]+)`", text))
    assert refs
    for ref in refs:
        assert (SKILL_DIR / ref).is_file(), ref


@pytest.mark.parametrize("path", JSON_MANIFESTS)
def test_json_manifest_parses(path):
    json.loads((PKG / path).read_text())


def test_claude_hook_runs_the_skill_script():
    hooks = json.loads((PKG / "hooks/hooks.json").read_text())
    command = hooks["hooks"]["Stop"][0]["hooks"][0]["command"]
    assert "skills/review-loop/scripts/review-loop.py" in command
    assert "${CLAUDE_PLUGIN_ROOT}" in command
    assert command.endswith("hook --host claude")
    # The plugin's hook must get the same time as one `review-loop install claude` writes.
    assert hooks["hooks"]["Stop"][0]["hooks"][0]["timeout"] == HOOK_TIMEOUT


def test_marketplace_lists_the_plugin():
    plugin = json.loads((PKG / ".claude-plugin/plugin.json").read_text())
    market = json.loads((PKG / ".claude-plugin/marketplace.json").read_text())
    entry = market["plugins"][0]
    assert entry["name"] == plugin["name"] == "review-loop"
    assert entry["source"] == "./"
    assert not plugin["name"].startswith("claude-")  # reserved prefix


def test_one_version_string_everywhere():
    pyproject = tomllib.loads((PKG / "pyproject.toml").read_text())["project"]
    versions = {"review_loop.__version__": __version__, "pyproject.toml": pyproject["version"]}
    for path in JSON_MANIFESTS:
        data = json.loads((PKG / path).read_text())
        if "version" in data:
            versions[path] = data["version"]
        for entry in data.get("plugins", []):
            if "version" in entry:
                versions[f"{path} plugins[{entry['name']}]"] = entry["version"]
    assert {"plugin.json", ".claude-plugin/plugin.json"} <= set(versions)
    assert set(versions.values()) == {__version__}, versions


def test_pyproject_declares_a_stdlib_only_package():
    project = tomllib.loads((PKG / "pyproject.toml").read_text())["project"]
    assert project["name"] == "review-loop"
    assert project["requires-python"] == ">=3.11"
    assert project["dependencies"] == []


def read_default_rules() -> list[dict[str, Any]]:
    path = SKILL_DIR / "references/standards/default.toml"
    rules: list[dict[str, Any]] = tomllib.loads(path.read_text())["rule"]
    return rules


def test_default_pack_rules_are_complete_and_unique():
    rules = read_default_rules()
    assert rules
    for rule in rules:
        for key in ("id", "version", "level", "title", "text"):
            assert rule.get(key), (rule.get("id"), key)
        assert rule["level"] in ("MUST", "SHOULD"), rule["id"]
    ids = [r["id"] for r in rules]
    assert len(ids) == len(set(ids))


def test_default_pack_has_no_factory_only_rules():
    ids = {r["id"] for r in read_default_rules()}
    assert not ids & {"ENG-003", "ENG-010", "ENG-016"}
    for rule in read_default_rules():
        assert "flyte" not in (rule["text"] + rule["why"] + rule["check"]).lower(), rule["id"]


def test_judge_templates_hold_no_rule_ids():
    """Judges review against the loaded standards, so no rule ID may be baked into a prompt template."""
    rule_id = re.compile(r"[A-Z]+-[0-9]{3}")
    templates = sorted((SKILL_DIR / "references" / "judges").glob("*.md"))
    assert templates
    hits = [
        f"{path.name}:{number}: {line}"
        for path in templates
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1)
        if rule_id.search(line)
    ]
    assert hits == []


def copy_package(dest: Path) -> Path:
    """Copy the package as a fresh checkout has it: no venv, no tool caches."""
    ignore = shutil.ignore_patterns(
        ".git", ".venv", "__pycache__", ".mypy_cache", ".ruff_cache", ".pytest_cache"
    )
    return Path(shutil.copytree(PKG, dest / "pkg", ignore=ignore, symlinks=True))


def has_leftover(text: str, old: str, new: str) -> bool:
    """Return whether `text` still names `old`, case-insensitively, outside every occurrence of `new`.

    When the new name contains the old one (`fooz` renamed to `foozgate1`), each new name holds the
    old as a substring; those are not leftovers. Stripping the new name from the text first would be
    wrong the other way round: renaming `gatekeep` to `gate` would hide a real `gatekeep`.
    """
    covered = [m.span() for m in re.finditer(re.escape(new), text, re.IGNORECASE)]
    return any(
        not any(start <= m.start() and m.end() <= end for start, end in covered)
        for m in re.finditer(re.escape(old), text, re.IGNORECASE)
    )


@pytest.mark.parametrize(
    ("text", "old", "new", "expected"),
    [
        ("foozgate1 and FoozGate1", "fooz", "foozgate1", False),
        ("foozgate1 and a plain fooz", "fooz", "foozgate1", True),
        ("FOOZ_STATE_DIR", "fooz", "foozgate1", True),
        # Not the real name here: rename.sh would rewrite these examples too.
        ("gate and gatekeep", "gatekeep", "gate", True),
        ("gate only", "gatekeep", "gate", False),
        ("GateKeep", "gatekeep", "zq", True),
    ],
)
def test_has_leftover_ignores_only_the_old_name_inside_the_new(text, old, new, expected):
    assert has_leftover(text, old, new) is expected


# Third-party names that contain ours; rename.sh keeps them, so they are not leftovers (its `protected`).
PROTECTED = ["hamelsmu/claude-review-loop"]


def is_recorded(relative: Path) -> bool:
    """Whether a path is a record (evidence, or the naming record), which rename.sh leaves as written."""
    text = relative.as_posix()
    return (
        text.startswith("bench/runs/")
        or text == "docs/naming.md"
        or re.match(r"docs/evidence/[^/]+/run", text) is not None
    )


RESULTS = Path("bench/RESULTS.md")


def strip_protected_names(path: Path) -> str:
    """Return the file's text with the protected third-party names cut out.

    For bench/RESULTS.md only the hand-written Analysis: the part before it is generated from the run
    records, whose quoted block reasons keep the name they ran under (checked against them below).
    """
    text = path.read_bytes().decode("latin-1")
    if path.as_posix().endswith(RESULTS.as_posix()):
        text = text[text.index("## Analysis") :]
    for name in PROTECTED:
        text = text.replace(name, "")
    return text


# A shorter and a longer name than the current one, one of them hyphenated. A name much longer than
# these can push a string or comment past the line-length limit, which no formatter can wrap;
# docs/naming.md says so.
@pytest.mark.parametrize("new", ["zq", "zorbit-gate1"])
def test_rename_leaves_no_old_name_and_formats_clean(tmp_path, new):
    copy = copy_package(tmp_path)
    recorded = {
        path.relative_to(copy): path.read_bytes()
        for path in copy.rglob("*")
        if path.is_file() and is_recorded(path.relative_to(copy))
    }
    assert any(path.parts[0] == "bench" for path in recorded)
    assert any(path.parts[0] == "docs" for path in recorded)
    assert Path("docs/naming.md") in recorded
    # rename.sh finds ruff on PATH when the copy has no .venv: give it the one running these tests.
    env = os.environ | {"PATH": f"{Path(sys.executable).parent}{os.pathsep}{os.environ['PATH']}"}
    subprocess.run(
        ["bash", "rename.sh", NAME, new], cwd=copy, env=env, check=True, capture_output=True
    )
    spellings = [(NAME, new), (NAME.replace("-", "_"), new.replace("-", "_"))]
    leftovers = [
        str(path.relative_to(copy))
        for path in copy.rglob("*")
        if not is_recorded(path.relative_to(copy))
        and any(
            has_leftover(path.name, old, renamed)
            or (path.is_file() and has_leftover(strip_protected_names(path), old, renamed))
            for old, renamed in spellings
        )
    ]
    assert leftovers == []
    # A third-party name that contains ours is not rewritten into a dead link.
    assert "https://github.com/hamelsmu/claude-review-loop" in (copy / "README.md").read_text()
    # RESULTS.md still opens with exactly what the renamed bench/report.py makes of the records.
    runs = sorted((copy / "bench" / "runs").glob("run*.json"), key=lambda p: int(p.stem[3:]))
    generated = subprocess.run(
        [sys.executable, "bench/report.py", *map(str, runs)],
        cwd=copy,
        check=True,
        capture_output=True,
        text=True,
    ).stdout
    results = (copy / RESULTS).read_text(encoding="utf-8")
    assert results.partition("## Analysis")[0].rstrip("\n") == generated.rstrip("\n")
    assert f"{new} review" in generated  # the condition label is under the new name
    # Recorded evidence is byte-identical: a rename does not rewrite what was recorded.
    assert {path: (copy / path).read_bytes() for path in recorded} == recorded
    assert find_misattributed_names(copy, new) == []
    for args in (["format", "--check", "."], ["check", "."]):
        lint = subprocess.run(
            [sys.executable, "-m", "ruff", *args], cwd=copy, capture_output=True, text=True
        )
        assert lint.returncode == 0, lint.stdout + lint.stderr
    launcher = ["python3", f"skills/{new}/scripts/{new}.py"]
    version = subprocess.run([*launcher, "--version"], cwd=copy, capture_output=True, text=True)
    assert version.stdout.startswith(f"{new} "), version.stdout + version.stderr
    subprocess.run([*launcher, "--help"], cwd=copy, check=True, capture_output=True)
    assert (copy / "skills" / new / "scripts" / new.replace("-", "_") / "__init__.py").is_file()


# A statement that cites a recorded run must not spell a product name in a code span: a rename
# rewrites the span to the new name, which the recorded run never had. The Runs table in
# bench/RESULTS.md carries each run's recorded name instead.
RUN_CITATION = re.compile(r"\b(?:e2e|runs?)\s*\d|\brun\d+-", re.IGNORECASE)
CODE_SPAN = re.compile(r"`[^`\n]+`")
RECORDED_AS_CELL = re.compile(r"^\| (\d+) \| `([^`]+)` \|", re.MULTILINE)
E2E_DIR = Path("docs/evidence/e2e-claude")


def split_statements(text: str) -> list[str]:
    """Split markdown into statements: each paragraph, and each table row and list item on its own."""
    statements: list[str] = []
    paragraph: list[str] = []
    for line in [*text.splitlines(), ""]:
        if line.startswith("|"):
            statements += ["\n".join(paragraph), line] if paragraph else [line]
            paragraph = []
        elif re.match(r"\s*[-*] ", line):
            if paragraph:
                statements.append("\n".join(paragraph))
            paragraph = [line]
        elif line.strip():
            paragraph.append(line)
        elif paragraph:
            statements.append("\n".join(paragraph))
            paragraph = []
    return statements


def find_names_stated_about_runs(text: str, names: list[str]) -> list[str]:
    """Return code spans that spell a product name inside a statement citing a recorded run."""
    return [
        span
        for statement in split_statements(text)
        if RUN_CITATION.search(statement)
        for span in CODE_SPAN.findall(statement)
        if any(n in span for n in names)
    ]


def read_recorded_names(pkg: Path) -> dict[int, str]:
    """Return the name each benchmark run was recorded under: its non-`plain` condition."""
    names = {}
    for path in (pkg / "bench" / "runs").glob("run*.json"):
        conditions = json.loads(path.read_text(encoding="utf-8"))["meta"]["conditions"]
        (names[int(path.stem[3:])],) = (c for c in conditions if c != "plain")
    return names


def find_misattributed_names(pkg: Path, name: str) -> list[str]:
    """Return what in the docs and evidence names a product name a recorded run did not have."""
    recorded = read_recorded_names(pkg)
    name_id = name.replace("-", "_")
    names = [name, name_id, name_id.upper(), name[:1].upper() + name[1:], *recorded.values()]
    problems = []
    for doc in list_markdown_files(pkg):
        relative = doc.relative_to(pkg)
        if is_recorded(relative):
            continue
        text = doc.read_text(encoding="utf-8")
        if relative == RESULTS:
            text = text[text.index("## Analysis") :]
        problems += [
            f"{relative}: {span} is stated about a recorded run"
            for span in find_names_stated_about_runs(text, names)
        ]
    results = (pkg / RESULTS).read_text(encoding="utf-8")
    for run, cell in RECORDED_AS_CELL.findall(results):
        if recorded.get(int(run)) != cell:
            problems.append(
                f"{RESULTS}: run {run} is recorded as {recorded.get(int(run))}, not {cell}"
            )
    for directory in sorted((pkg / E2E_DIR).glob("run[0-9]*-*")):
        run = int(re.match(r"run(\d+)-", directory.name)[1])  # type: ignore[index]
        files = [f for f in directory.rglob("*") if f.is_file()]
        if not any(recorded.get(run, "\0").encode() in f.read_bytes() for f in files):
            problems.append(f"{E2E_DIR / directory.name}: no file names {recorded.get(run)}")
    return problems


def test_docs_name_no_product_in_statements_about_recorded_runs():
    assert find_misattributed_names(PKG, NAME) == []


@pytest.mark.parametrize(
    ("text", "found"),
    [
        ("run 7 was installed as `zq@zq`.", ["`zq@zq`"]),
        ("| Claude | `zq install claude` | run 3 |", ["`zq install claude`"]),
        ("Run 7 used `zq`.\n\nSee `zq` for the rest.", ["`zq`"]),
        ("`zq` is the tool.\n\nRun 7 passed.", []),
        ("run 7 was installed under the product name zq.", []),
        ("| Claude | `zq install claude` |\n| Codex | run 3 |", []),
    ],
)
def test_find_names_stated_about_runs(text, found):
    assert find_names_stated_about_runs(text, ["zq"]) == found


LAUNCHER = SKILL_DIR / "scripts" / f"{NAME}.py"


def list_markdown_files(root: Path = PKG) -> list[Path]:
    """The package's own markdown: not the venv, and not the benchmark fixtures, which are data."""
    skipped = {".venv", ".pytest_cache", "cases"}
    return sorted(p for p in root.rglob("*.md") if not skipped & set(p.relative_to(root).parts))


def list_heading_anchors(text: str) -> set[str]:
    """GitHub's anchors for a file's headings: lower case, punctuation dropped, spaces to hyphens."""
    headings = re.findall(r"^#+ +(.+?) *$", text, re.MULTILINE)
    return {re.sub(r"[^\w\- ]", "", h.lower()).replace(" ", "-") for h in headings}


def test_every_relative_markdown_link_resolves():
    broken = []
    for doc in list_markdown_files():
        text = doc.read_text(encoding="utf-8")
        for target in re.findall(r"\]\(([^)\s]+)\)", text):
            if re.match(r"[a-z]+:", target):
                continue  # a URL, not a path in this package
            path, _, anchor = target.partition("#")
            resolved = (doc.parent / path).resolve() if path else doc
            if not resolved.exists():
                broken.append(f"{doc.relative_to(PKG)}: {target}")
            elif anchor and resolved.suffix == ".md":
                if anchor not in list_heading_anchors(resolved.read_text(encoding="utf-8")):
                    broken.append(f"{doc.relative_to(PKG)}: {target} (no such heading)")
    assert broken == []


def collect_documented_commands() -> dict[str, set[str]]:
    """Map each `review-loop <subcommand>` written in the docs' code to the --flags written after it."""
    code = re.compile(r"```.*?```|`[^`\n]+`", re.DOTALL)
    command = re.compile(rf"\b{NAME} ([a-z][a-z-]*)([^`\n]*)")
    found: dict[str, set[str]] = {}
    for doc in list_markdown_files():
        if doc.parent.name == "bench" or "evidence" in doc.parts:
            continue  # recorded reviewer output, quoted as it was
        for span in code.findall(doc.read_text(encoding="utf-8")):
            for sub, rest in command.findall(span):
                found.setdefault(sub, set()).update(re.findall(r"--[a-z][a-z-]*", rest))
    return found


def test_every_documented_subcommand_and_flag_exists():
    commands = collect_documented_commands()
    assert {"pin", "review", "install"} <= set(commands)  # the scan finds what the docs use
    for sub, flags in sorted(commands.items()):
        help_text = subprocess.run(
            [sys.executable, str(LAUNCHER), sub, "--help"], capture_output=True, text=True
        )
        assert help_text.returncode == 0, f"`{NAME} {sub}` is documented but does not exist"
        missing = [flag for flag in sorted(flags) if flag not in help_text.stdout]
        assert missing == [], f"`{NAME} {sub}` is documented with {missing}"


def test_license_and_notice():
    assert (PKG / "LICENSE").read_text().lstrip().startswith("Apache License")
    assert "unionai-oss/flyte-agent-factory" in (PKG / "NOTICE").read_text()


def test_no_factory_name_in_product_plugin_or_skill_names():
    names = [json.loads((PKG / p).read_text()).get("name", "") for p in JSON_MANIFESTS]
    names += [p.name for p in (PKG / "skills").iterdir()]
    names += [p.name for p in (PKG / ".claude-plugin").iterdir()]
    names.append(parse_frontmatter((SKILL_DIR / "SKILL.md").read_text())[0]["name"])
    assert not [n for n in names if "flyte" in n.lower()]


def test_skill_markdown_is_self_contained():
    """A skill-only install (only `skills/review-loop/` copied) has no `docs/`: nothing may point there."""
    # Upper-case names such as `CRITERIA.md` are files of the reviewed repo, not of the skill.
    named = re.compile(r"\]\(([^)#\s]+)[^)]*\)|`((?:[a-z][\w-]*/)*[a-z][\w-]*\.md)`")
    for md in SKILL_DIR.rglob("*.md"):
        text = md.read_text(encoding="utf-8")
        assert "docs/" not in text, f"{md.relative_to(PKG)} refers to docs/"
        for link, code in named.findall(text):
            target = link or code
            if re.match(r"[a-z]+:", target):  # a URL
                continue
            # `references/x.md` is written from the skill root, a bare `x.md` from the file's directory.
            base = SKILL_DIR if target.startswith("references/") else md.parent
            assert (base / target).exists(), (
                f"{md.relative_to(PKG)} names {target}, which is missing"
            )


def test_readme_antigravity_install_section_matches_the_host_table():
    readme = (PKG / "README.md").read_text(encoding="utf-8")
    section = readme.split("### Antigravity", 1)[1].split("\n### ", 1)[0]
    rows = {
        line.split("|")[1].strip(): line.split("|")[4].strip()
        for line in readme.splitlines()
        if line.startswith("| Antigravity")
    }
    assert rows["Antigravity CLI (`agy`)"].strip("*").lower() in section.lower()
    assert "advisory only" in rows["Antigravity IDE"].lower()
    assert "Antigravity CLI (`agy`): enforced per documentation" in section


def test_naming_records_both_owner_decisions():
    naming = (PKG / "docs" / "naming.md").read_text(encoding="utf-8")
    table = naming.split("## Owner decisions", 1)[1].split("\n\n", 2)[1]
    # naming.md is a record that rename.sh leaves as written, so match the decision, not the name.
    assert re.search(r"^\| Product name \| \*\*Decided: `[a-z][a-z0-9-]*`\*\*", table, re.MULTILINE)
    assert "| Public repository owner/name |" in table
    assert re.search(
        r"^\| Public repository owner/name \| \*\*Decided: `[\w.-]+/[\w.-]+`\*\*",
        table,
        re.MULTILINE,
    )


def run_isolated(launcher: Path, tmp_path: Path) -> subprocess.CompletedProcess[str]:
    """Run `launcher --version` under `python3 -I` from another directory, with no PYTHONPATH."""
    env = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"}
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir(exist_ok=True)
    return subprocess.run(
        [sys.executable, "-I", str(launcher), "--version"],
        cwd=elsewhere,
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
    )


def test_the_launcher_runs_under_isolated_mode(tmp_path):
    # -I drops the script's directory from sys.path, so the launcher has to add it itself.
    done = run_isolated(SKILL_DIR / "scripts" / "review-loop.py", tmp_path)
    assert done.returncode == 0, done.stderr
    assert done.stdout.strip() == f"{NAME} {__version__}"


def test_an_installed_launcher_runs_under_isolated_mode(tmp_path):
    install.install("claude", tmp_path / "repo")
    launcher = tmp_path / "repo/.claude/skills/review-loop/scripts/review-loop.py"
    done = run_isolated(launcher, tmp_path)
    assert done.returncode == 0, done.stderr
    assert done.stdout.strip() == f"{NAME} {__version__}"


def test_the_launcher_runs_under_isolated_mode_through_a_symlink(tmp_path):
    link = tmp_path / "bin" / "review-loop"
    link.parent.mkdir()
    link.symlink_to(SKILL_DIR / "scripts" / "review-loop.py")
    done = run_isolated(link, tmp_path)
    assert done.returncode == 0, done.stderr
    assert done.stdout.strip() == f"{NAME} {__version__}"
