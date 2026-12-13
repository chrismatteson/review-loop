"""Load and merge the TOML config: built-in defaults, then user, then repo.

Layers: `$XDG_CONFIG_HOME/review-loop/config.toml` (default `~/.config/...`), then
`<root>/.review-loop/config.toml`.
Scalars and lists of a later layer replace earlier ones. `[standards]` is not merged here: each layer's
table is kept as a `StandardsLayer` for `standards.py`, which has its own merge rules.
"""

from __future__ import annotations

import os
import shlex
import tomllib
from dataclasses import dataclass, field, fields
from pathlib import Path
from typing import Any

from .install import HOOK_TIMEOUT
from .textio import read_text

# The hook's one time budget: the review (`[review] deadline`), then an extension command on its own
# clock, then the wrap-up, all inside the host's hook timeout.
EXTENSION_TIMEOUT = 60
# Reserve for what follows the deadline: killing the reviewers (procs.GRACE), the ledger and report
# writes, and a git call (gitwork.GIT_TIMEOUT, 120 s) that started just before the deadline. Must stay
# at least GIT_TIMEOUT + GRACE; a test checks it.
WRAP_UP = 240
MAX_DEADLINE = HOOK_TIMEOUT - EXTENSION_TIMEOUT - WRAP_UP

CRAFT_POLICIES = ("must-rule", "always", "never")
ENGINES = ("auto", "claude", "codex", "antigravity", "custom")
# One template per judge in `references/judges/`; a test checks each name has one.
JUDGES = ("completeness", "correctness", "craft")


class ConfigError(Exception):
    """A config file is unreadable or has a key or value this version does not know."""


@dataclass
class GateConfig:
    """`[gate]`: the mechanical pre-review gate."""

    checks: list[str] = field(default_factory=list)
    check_timeout: int = 900
    require_commit: bool = False
    enforce: str = "repo"  # "repo": only where .review-loop/ exists; "always": every git repo


@dataclass
class ReviewConfig:
    """`[review]`: the judges and the round budget."""

    judges: list[str] = field(default_factory=lambda: ["completeness", "correctness", "craft"])
    max_rounds: int = 8
    craft_blocking: str = "must-rule"
    # Seconds for one whole review, lock wait included. At most MAX_DEADLINE, so the review ends itself,
    # records why and kills its reviewers, and an extension command runs, before the host kills the hook.
    deadline: int = 3000


DEFAULT_REVIEWER_TIMEOUT = 1200


@dataclass
class ReviewerConfig:
    """`[reviewer]`: which engine CLI runs the judges."""

    engine: str = "auto"
    model: str = ""
    timeout: int = DEFAULT_REVIEWER_TIMEOUT
    command: list[str] = field(default_factory=list)


@dataclass
class HooksConfig:
    """`[hooks]`: extension commands that receive the outcome JSON on stdin."""

    on_pass: list[str] = field(default_factory=list)
    on_block: list[str] = field(default_factory=list)
    on_escalate: list[str] = field(default_factory=list)


@dataclass
class StandardsLayer:
    """One config file's `[standards]` table, with where relative pack paths are resolved from."""

    source: str
    base_dir: Path
    packs: list[str] | None = None
    extend: bool = True
    disable: list[str] = field(default_factory=list)
    rules: list[dict[str, Any]] = field(default_factory=list)


@dataclass
class Config:
    """The merged config for one repo."""

    gate: GateConfig = field(default_factory=GateConfig)
    review: ReviewConfig = field(default_factory=ReviewConfig)
    reviewer: ReviewerConfig = field(default_factory=ReviewerConfig)
    hooks: HooksConfig = field(default_factory=HooksConfig)
    standards_layers: list[StandardsLayer] = field(default_factory=list)


_SECTIONS: dict[str, type] = {
    "gate": GateConfig,
    "review": ReviewConfig,
    "reviewer": ReviewerConfig,
    "hooks": HooksConfig,
}


def locate_user_config() -> Path:
    """Return the user-level config file path."""
    base = os.environ.get("XDG_CONFIG_HOME") or str(Path.home() / ".config")
    return Path(base) / "review-loop" / "config.toml"


def locate_repo_config(root: Path) -> Path:
    """Return the repo-level config file path."""
    return root / ".review-loop" / "config.toml"


def read_repo_config_text(root: Path) -> str:
    """Return the repo config file's text, "" when there is none (what `pin` stores)."""
    return _read_config_text(locate_repo_config(root))


def read_user_config_text() -> str:
    """Return the user config file's text, "" when there is none (what `pin` stores)."""
    return _read_config_text(locate_user_config())


def _read_config_text(path: Path) -> str:
    return read_text(path, ConfigError) if path.is_file() else ""


def _parse_toml(path: Path, text: str | None = None) -> dict[str, Any]:
    try:
        return tomllib.loads(read_text(path, ConfigError) if text is None else text)
    except tomllib.TOMLDecodeError as exc:
        raise ConfigError(f"{path}: {exc}") from exc
    except RecursionError as exc:  # tomllib recurses once per nested array or table
        raise ConfigError(f"{path}: nested too deeply to parse") from exc


def list_changed_sections(path: Path, old_text: str, new_text: str) -> list[str]:
    """Return the top-level tables (`reviewer`, `gate`...) that differ between two texts of a config."""
    old, new = _parse_toml(path, old_text), _parse_toml(path, new_text)
    return sorted(k for k in old.keys() | new.keys() if old.get(k) != new.get(k))


def _apply_section(config: Config, name: str, table: object, source: Path) -> None:
    if not isinstance(table, dict):
        raise ConfigError(f"{source}: [{name}] must be a table")
    section = getattr(config, name)
    known = {f.name: f for f in fields(section)}
    for key, value in table.items():
        if key not in known:
            raise ConfigError(f"{source}: unknown key [{name}] {key}")
        current = getattr(section, key)
        if type(value) is not type(current):
            raise ConfigError(f"{source}: [{name}] {key} must be {type(current).__name__}")
        # Every list key is a list of strings (commands, argv, judge names).
        if isinstance(value, list) and not all(isinstance(v, str) for v in value):
            raise ConfigError(f"{source}: [{name}] {key} must be a list of strings")
        setattr(section, key, value)


def _parse_standards_layer(table: object, source: Path) -> StandardsLayer:
    if not isinstance(table, dict):
        raise ConfigError(f"{source}: [standards] must be a table")
    unknown = set(table) - {"packs", "extend", "disable", "rule"}
    if unknown:
        raise ConfigError(f"{source}: unknown key [standards] {sorted(unknown)[0]}")
    layer = StandardsLayer(str(source), source.parent)
    layer.packs = table.get("packs")
    layer.extend = table.get("extend", True)
    layer.disable = table.get("disable", [])
    layer.rules = table.get("rule", [])
    if not (isinstance(layer.rules, list) and all(isinstance(r, dict) for r in layer.rules)):
        raise ConfigError(f"{source}: [[standards.rule]] entries must be tables")
    if not isinstance(layer.extend, bool):
        raise ConfigError(f"{source}: [standards] extend must be bool")
    for key in ("packs", "disable"):
        value = getattr(layer, key)
        if value is not None and not (
            isinstance(value, list) and all(isinstance(v, str) for v in value)
        ):
            raise ConfigError(f"{source}: [standards] {key} must be a list of strings")
    return layer


def _validate(config: Config, source: Path) -> None:
    if config.review.craft_blocking not in CRAFT_POLICIES:
        raise ConfigError(
            f"{source}: [review] craft_blocking must be one of {', '.join(CRAFT_POLICIES)}"
        )
    if config.reviewer.engine not in ENGINES:
        raise ConfigError(f"{source}: [reviewer] engine must be one of {', '.join(ENGINES)}")
    _validate_checks(config.gate.checks, source)
    if config.gate.enforce not in ("repo", "always"):
        raise ConfigError(f'{source}: [gate] enforce must be "repo" or "always"')
    _validate_judges(config.review.judges, source)
    # These load as ints but cannot work: a zero timeout fails every check or judge, and zero rounds
    # escalates before any review. Rejecting them here makes `pin` refuse them instead of the gate failing.
    for name, value in (
        ("[gate] check_timeout", config.gate.check_timeout),
        ("[reviewer] timeout", config.reviewer.timeout),
        ("[review] max_rounds", config.review.max_rounds),
        ("[review] deadline", config.review.deadline),
    ):
        if value < 1:
            raise ConfigError(f"{source}: {name} must be at least 1")
    if config.review.deadline > MAX_DEADLINE:
        raise ConfigError(
            f"{source}: [review] deadline must be at most {MAX_DEADLINE}s: the hook timeout of "
            f"{HOOK_TIMEOUT}s minus {EXTENSION_TIMEOUT}s for an extension command and {WRAP_UP}s to "
            "wrap up, or the host kills the hook before it can record why it stopped"
        )


def _validate_judges(judges: list[str], source: Path) -> None:
    if not judges:
        raise ConfigError(f"{source}: [review] judges must name at least one judge")
    for judge in judges:
        if judge not in JUDGES:
            raise ConfigError(
                f"{source}: [review] judges: unknown judge {judge!r}; known: {', '.join(JUDGES)}"
            )
    if len(set(judges)) != len(judges):
        raise ConfigError(f"{source}: [review] judges lists a judge twice")


def _validate_checks(checks: list[str], source: Path) -> None:
    for check in checks:
        try:
            argv = shlex.split(check) if isinstance(check, str) else []
        except ValueError as exc:
            raise ConfigError(f"{source}: [gate] checks entry {check!r}: {exc}") from exc
        if not argv:
            raise ConfigError(f"{source}: [gate] checks entries must be non-empty command strings")


def load_config(
    root: Path | None, repo_text: str | None = None, user_text: str | None = None
) -> Config:
    """Return the merged config for the repo at `root` (user layer only when `root` is None).

    `repo_text` and `user_text` replace the live content of the repo and user files: the review uses the
    text pinned with the task, so the agent under review cannot loosen its own gate by editing
    `.review-loop/config.toml` or the user config, which it can write just as well. "" is an absent file.
    """
    # The built-in layer: the default pack. A missing built-in pack is reported by `standards`, not here.
    config = Config(standards_layers=[StandardsLayer("built-in", Path("."), packs=["default"])])
    paths = [locate_user_config()] + ([locate_repo_config(root)] if root else [])
    for path in paths:
        pinned = repo_text if root and path == locate_repo_config(root) else user_text
        if pinned is None and not path.is_file():
            continue
        for name, table in _parse_toml(path, pinned).items():
            if name == "standards":
                config.standards_layers.append(_parse_standards_layer(table, path))
            elif name in _SECTIONS:
                _apply_section(config, name, table, path)
            else:
                raise ConfigError(f"{path}: unknown section [{name}]")
        _validate(config, path)
    return config
