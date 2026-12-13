"""Standards: load rule packs (TOML or factory-format markdown), merge layers, render for judges.

Merge order: built-in default layer -> user config -> repo config. Within a layer, `packs` are appended
to the inherited list (`extend = true`) or replace it (`extend = false`); `disable` removes rules by ID
(any version) or `ID@version`; inline `[[standards.rule]]` tables are rules too. The same ID later wins.
A pack is a bare built-in name, a file, or a directory (its `*.toml` and `*.md` files, not recursive).
A pack a config file names that is not there is an error. A review passes the repo's pack texts as
pinned with the task (`resolve_standards(pinned=...)`), so the files on disk are not what it applies.
The factory-markdown reader follows `_standards.py` in flyte-agent-factory (rule heading regex).
"""

from __future__ import annotations

import re
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .config import Config, StandardsLayer
from .textio import read_text

BUILTIN_DIR = Path(__file__).resolve().parents[2] / "references" / "standards"
LEVELS = ("MUST", "SHOULD")
_ID_PATTERN = r"[A-Za-z][A-Za-z0-9._-]*"
_ID = re.compile(_ID_PATTERN)
_RULE_KEYS = {"id", "version", "level", "title", "text", "why", "check"}
_REQUIRED_KEYS = ("id", "level", "text")
_PACK_KEYS = {"pack", "version", "rule"}
_DISABLE = re.compile(rf"{_ID_PATTERN}(?:@\d+)?")
# The factory's rule heading (`## ENG-004 MUST`), plus `## ENG-004@2 MUST` for a version.
_HEADING = re.compile(
    rf"^## (?P<id>{_ID_PATTERN})(?:@(?P<version>\d+))? (?P<level>MUST|SHOULD)[ \t]*\n"
    r"(?P<body>.*?)(?=^## |\Z)",
    re.MULTILINE | re.DOTALL,
)
_LABELLED = re.compile(r"^(Why|Check|Enforced):[ \t]*(.*)$", re.IGNORECASE)


class StandardsError(Exception):
    """A rule file is unreadable or a rule is malformed."""


@dataclass(frozen=True)
class Rule:
    """One standards rule."""

    id: str
    version: int
    level: str
    title: str
    text: str
    why: str = ""
    check: str = ""
    source: str = ""

    @property
    def key(self) -> str:
        """Return the cited form, `ID@version`."""
        return f"{self.id}@{self.version}"


@dataclass
class Resolved:
    """The active rule set and anything worth warning about."""

    rules: list[Rule] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    def select_must(self) -> list[Rule]:
        """Return the MUST rules."""
        return [r for r in self.rules if r.level == "MUST"]


def _build_rule(raw: dict[str, Any], source: str) -> Rule:
    """Return the Rule for `raw` (one TOML table or one markdown heading), or raise StandardsError.

    The single place a rule is validated, so a malformed one fails the same way from every reader. A rule
    that loads but means something else (an `id` with an `@`, a typo'd key) would be applied silently.
    """
    label = f"{source}: rule {raw['id']}" if isinstance(raw.get("id"), str) else f"{source}: rule"
    unknown = sorted(set(raw) - _RULE_KEYS)
    if unknown:
        raise StandardsError(
            f"{label}: unknown key {unknown[0]} (known: {', '.join(sorted(_RULE_KEYS))})"
        )
    for key in _REQUIRED_KEYS:
        if key not in raw:
            raise StandardsError(f"{label}: missing {key}")
    rule_id = raw["id"]
    if not isinstance(rule_id, str) or not _ID.fullmatch(rule_id):
        hint = (
            "; put the version in `version`" if isinstance(rule_id, str) and "@" in rule_id else ""
        )
        raise StandardsError(f"{label}: id {rule_id!r} must match {_ID_PATTERN}{hint}")
    version = raw.get("version", 1)
    if type(version) is not int or version < 1:  # `type`, not isinstance: True is an int
        raise StandardsError(f"{label}: version must be an integer of 1 or more, got {version!r}")
    level = raw["level"]
    if not isinstance(level, str) or level.upper() not in LEVELS:
        raise StandardsError(f"{label}: level must be MUST or SHOULD")
    for key in ("title", "text", "why", "check"):
        if key in raw and not isinstance(raw[key], str):
            raise StandardsError(f"{label}: {key} must be a string")
    text = raw["text"].strip()
    if not text:
        raise StandardsError(f"{label}: text is empty")
    return Rule(
        id=rule_id,
        version=version,
        level=level.upper(),
        title=raw.get("title") or text.splitlines()[0][:100],
        text=text,
        why=raw.get("why", ""),
        check=raw.get("check", ""),
        source=source,
    )


def _build_rules(tables: list[dict[str, Any]], source: str) -> list[Rule]:
    """Return the rules of `tables`, refusing an ID used twice (the later would silently win)."""
    rules = [_build_rule(t, source) for t in tables]
    seen: set[str] = set()
    for rule in rules:
        if rule.id in seen:
            raise StandardsError(f"{source}: rule {rule.id} is defined twice")
        seen.add(rule.id)
    return rules


def _read_markdown(text: str, source: str) -> list[Rule]:
    tables = []
    for match in _HEADING.finditer(text):
        paragraphs: list[str] = []
        labelled: dict[str, str] = {}
        for block in re.split(r"\n\s*\n", match.group("body").strip()):
            label = _LABELLED.match(block.strip())
            if label:
                labelled[label.group(1).lower()] = label.group(2).strip()
            elif block.strip():
                paragraphs.append(block.strip())
        body = "\n\n".join(paragraphs)
        title = (
            re.split(r"(?<=[.;:])\s", body, maxsplit=1)[0].splitlines()[0][:100]
            if body
            else match["id"]
        )
        tables.append(
            {
                "id": match.group("id"),
                "version": int(match.group("version") or 1),
                "level": match.group("level"),
                "title": title,
                "text": body,
                "why": labelled.get("why", ""),
                "check": labelled.get("check", ""),
            }
        )
    return _build_rules(tables, source)


def load_pack(text: str, path: Path) -> list[Rule]:
    """Return the rules of one pack file's `text`: `.md` is factory-format markdown, anything else TOML."""
    if path.suffix == ".md":
        return _read_markdown(text, str(path))
    try:
        data = tomllib.loads(text)
    except tomllib.TOMLDecodeError as exc:
        raise StandardsError(f"{path}: {exc}") from exc
    except RecursionError as exc:  # tomllib recurses once per nested array or table
        raise StandardsError(f"{path}: nested too deeply to parse") from exc
    unknown = sorted(set(data) - _PACK_KEYS)
    if unknown:  # e.g. `[[rules]]`, whose rules would otherwise load as none
        raise StandardsError(
            f"{path}: unknown key {unknown[0]} (a pack has: {', '.join(sorted(_PACK_KEYS))})"
        )
    tables = data.get("rule", [])
    if not (isinstance(tables, list) and all(isinstance(t, dict) for t in tables)):
        raise StandardsError(f"{path}: [[rule]] entries must be tables")
    return _build_rules(tables, str(path))


def _locate_pack(name: str, layer: StandardsLayer, builtin_dir: Path) -> Path:
    """Return where pack `name` lives: a built-in pack by bare name, else a file or directory path."""
    if "/" not in name and not name.endswith((".toml", ".md")):
        return builtin_dir / f"{name}.toml"
    path = Path(name).expanduser()
    return path if path.is_absolute() else layer.base_dir / path


def _list_pack_files_at(path: Path) -> list[Path] | None:
    """Return the rule files at `path`, or None when nothing is there.

    A directory is a pack of its `*.toml` and `*.md` files (not recursive), so a standards directory
    such as the factory's loads by naming it once.
    """
    if path.is_dir():
        return sorted(p for p in path.iterdir() if p.suffix in (".toml", ".md") and p.is_file())
    return [path] if path.is_file() else None


def list_pack_files(layer: StandardsLayer, builtin_dir: Path = BUILTIN_DIR) -> list[Path]:
    """Return the rule files `layer` names that exist now, directories expanded (what `pin` freezes)."""
    return [
        p
        for name in layer.packs or []
        for p in _list_pack_files_at(_locate_pack(name, layer, builtin_dir)) or []
    ]


def _is_disabled(rule: Rule, disabled: set[str]) -> bool:
    return rule.id in disabled or rule.key in disabled


def resolve_standards(
    config: Config, builtin_dir: Path = BUILTIN_DIR, pinned: dict[Path, str] | None = None
) -> Resolved:
    """Return the active rules for `config`'s standards layers.

    `pinned` maps resolved pack file paths to the text frozen by `pin`. Those files are read from it,
    never from disk, so the agent under review cannot change the rules it is judged by.
    """
    resolved = Resolved()
    # Packs are collected across layers first (relative paths resolve against the layer that named them),
    # then loaded in order so a later pack's rule overrides an earlier one with the same ID.
    sources: list[tuple[str, StandardsLayer]] = []
    disabled: dict[str, str] = {}  # entry -> the config file that named it
    inline: list[Rule] = []
    for layer in config.standards_layers:
        if not layer.extend:
            sources, inline, disabled = [], [], {}
        sources += [(name, layer) for name in layer.packs or []]
        for entry in layer.disable:
            if not _DISABLE.fullmatch(entry):
                raise StandardsError(
                    f"{layer.source}: [standards] disable: {entry!r} must be ID or ID@version"
                )
            disabled[entry] = layer.source
        inline += _build_rules(layer.rules, f"{layer.source} [[standards.rule]]")
    by_id: dict[str, Rule] = {}
    loaded = [
        r
        for name, layer in sources
        for r in _load_named_pack(name, layer, builtin_dir, pinned or {}, resolved)
    ]
    for rule in loaded + inline:
        previous = by_id.get(rule.id)
        if previous and rule.version < previous.version:
            resolved.warnings.append(
                f"{rule.id}: {rule.source} has version {rule.version}, older than {previous.version} from "
                f"{previous.source}; the later one still wins"
            )
        by_id[rule.id] = rule
    resolved.rules = [r for r in by_id.values() if not _is_disabled(r, set(disabled))]
    for entry, source in disabled.items():
        if not any(_is_disabled(r, {entry}) for r in by_id.values()):
            resolved.warnings.append(f"{source}: [standards] disable: {entry} matches no rule")
    return resolved


def _load_named_pack(
    name: str,
    layer: StandardsLayer,
    builtin_dir: Path,
    pinned: dict[Path, str],
    resolved: Resolved,
) -> list[Rule]:
    path = _locate_pack(name, layer, builtin_dir)
    target = path.resolve()
    frozen = sorted(p for p in pinned if target in (p, p.parent))
    if frozen:
        return [r for p in frozen for r in load_pack(pinned[p], p)]
    files = _list_pack_files_at(path)
    if files is None:
        if layer.source == "built-in":
            # The shipped default pack is missing: an install problem to report, not a config error.
            resolved.warnings.append(f"standards pack not found: {name} (from {layer.source})")
            return []
        # A pack the user named that is not there is a config error (ENG-010): ignoring it would review
        # against fewer rules than configured without anyone noticing.
        raise StandardsError(f"{layer.source}: [standards] packs: {name} not found at {path}")
    return [r for p in files for r in load_pack(read_text(p, StandardsError), p)]


def format_rules(rules: list[Rule]) -> str:
    """Return the one-line-per-rule listing `review-loop standards` prints."""
    return "\n".join(f"{r.key} {r.level} {r.title} ({r.source})" for r in rules)


def render_for_judge(rules: list[Rule]) -> str:
    """Return the rules as the prompt text a judge reads."""
    parts = []
    for r in rules:
        lines = [f"### {r.key} {r.level}: {r.title}", r.text]
        if r.why:
            lines.append(f"Why: {r.why}")
        if r.check:
            lines.append(f"Check: {r.check}")
        parts.append("\n".join(lines))
    return "\n\n".join(parts)
