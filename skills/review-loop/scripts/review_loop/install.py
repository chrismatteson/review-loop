"""Install and uninstall the Stop hook (and the skill) for a host, by merging into its JSON config.

Writes are idempotent: running install twice gives byte-identical files. Install also writes an install
record (`state.locate_install_record`): for each config it changed, whether the file existed, its exact
original bytes and the launcher path it wrote into the hook; and every directory it had to create.
Uninstall reads that record instead of guessing from what is on disk afterwards. If the config is still
what install made it (our merge of the recorded original), the original bytes are written back, or the
file is deleted if install created it; so any layout, line ending or empty file comes back exactly. If
the user edited the config since, only our entries are removed and the file is rewritten in its nearest
layout (`_find_style`): their edits are kept, byte-exact layout is not. With no record entry (hook
written by hand, record lost) our entries are removed the same way, and no file is deleted. Uninstall
removes only entries whose command runs this package's launcher, and the skill copy when no other
installed host uses it and it matches the shipped skill byte for byte (otherwise it is kept, and the
reason is returned). A config of the wrong shape is refused, untouched, before anything is written.

The record is trusted only as far as the disk still agrees with it, by five rules:

1. One writer at a time: `install` and `uninstall` each run entirely under an exclusive flock on the
   base directory itself (so no lock file is left behind), the config read included, and give up after
   `LOCK_WAIT` seconds.
2. An entry counts only while its config still carries our hook. If the hook is gone the entry is
   forgotten, nothing is deleted on its strength, and the output says so.
3. A recorded directory counts only while something install put there (a config carrying our hook, or a
   skill copy) is still under it; both commands prune the record by this rule first. Uninstall then
   removes the recorded directories that are empty, whether or not this host had an entry: after
   pruning, those are the ones it just emptied. (Codex and antigravity share `.agents/skills`, so
   whichever is uninstalled last removes it.)
4. One spelling: record keys and directories are `base.resolve()` paths, the identity that names the
   record file. Paths written to the user's config and printed are as given.
5. Never overwrite what cannot be read (install refuses an unreadable record before copying anything),
   and never write what did not change (a no-op uninstall leaves the record byte- and mtime-stable).
"""

from __future__ import annotations

import base64
import copy
import errno
import json
import os
import re
import shlex
import shutil
import stat
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from . import state
from .textio import read_text

HOOK_TIMEOUT = 3600
# How long install and uninstall wait for another one to finish changing the same base.
LOCK_WAIT = 30.0
SKILL_DIR = Path(__file__).resolve().parents[2]
HOSTS = ("claude", "codex", "antigravity")
_SKILL_DIRS = {
    "claude": ".claude/skills",
    "codex": ".agents/skills",
    "antigravity": ".agents/skills",
}
CODEX_TRUST_NOTE = (
    "Codex: open `/hooks` in the Codex TUI and trust the new review-loop hook before it runs."
)


class InstallError(Exception):
    """A host config file cannot be merged into; it is left untouched."""


@contextmanager
def _lock_base(base: Path) -> Iterator[None]:
    """Hold an exclusive lock on the directory `base` for the block.

    The directory itself is locked, not a file in it: that leaves no lock file in the user's repo or
    home, and the install record's own directory is not the place either, since it is removed with the
    last record. Closing the descriptor releases the lock.
    """
    try:
        fd = os.open(base, os.O_RDONLY)
    except OSError as exc:
        raise InstallError(f"{base}: {exc}") from exc
    try:
        try:
            state.wait_for_flock(
                fd,
                LOCK_WAIT,
                InstallError,
                f"another install or uninstall is still changing {base}",
            )
        except OSError as exc:
            raise InstallError(f"cannot lock {base}: {exc}") from exc
        yield
    finally:
        os.close(fd)


def build_hook_command(host: str, launcher: Path) -> str:
    """Return the shell command a host runs on Stop."""
    return f"python3 {shlex.quote(str(launcher))} hook --host {host}"


# Antigravity's user-level locations differ from its workspace ones (`.agents/`).
_USER_OVERRIDES = {
    "antigravity": (".gemini/config/hooks.json", ".gemini/config/skills"),
}


def _locate_skill_root(host: str, base: Path, user: bool) -> Path:
    if user and host in _USER_OVERRIDES:
        return base / _USER_OVERRIDES[host][1]
    return base / _SKILL_DIRS[host]


def _locate_host_config(host: str, base: Path, user: bool = False) -> Path:
    if user and host in _USER_OVERRIDES:
        return base / _USER_OVERRIDES[host][0]
    return (
        base
        / {
            "claude": ".claude/settings.json",
            "codex": ".codex/hooks.json",
            "antigravity": ".agents/hooks.json",
        }[host]
    )


_OUR_HOOK = "scripts/review-loop.py hook --host"


def _is_our_command(text: str) -> bool:
    """Return whether `text` holds our hook command, whether it is shell-quoted or JSON-escaped."""
    return _OUR_HOOK in text.replace("'", "").replace('"', "").replace("\\", "")


def _is_ours(entry: object) -> bool:
    return isinstance(entry, dict) and _is_our_command(str(entry.get("command", "")))


# Antigravity's hook events. A definition may hold other keys too; they are not ours to check.
_ANTIGRAVITY_EVENTS = (
    "SessionStart",
    "PreToolUse",
    "PostToolUse",
    "PreInvocation",
    "PostInvocation",
    "Stop",
)

_DEFAULT_STYLE: dict[str, Any] = {"indent": 2, "newline": True}


def _load_json(path: Path) -> tuple[dict[str, Any], dict[str, Any]]:
    """Return the file's object and the `json.dumps` arguments that write it back in its own style."""
    if not path.is_file():
        return {}, _DEFAULT_STYLE
    text = read_text(path, InstallError)
    try:
        data = json.loads(text.strip() or "{}")
    except json.JSONDecodeError as exc:
        raise InstallError(f"{path}: not valid JSON ({exc})") from exc
    if not isinstance(data, dict):
        raise InstallError(f"{path}: expected a JSON object")
    return data, _find_style(text, data)


def _find_style(text: str, data: dict[str, Any]) -> dict[str, Any]:
    """Return how `text` is laid out, so that install then uninstall leaves the user's file byte-identical.

    One line is compact, with or without spaces after `,` and `:` (whichever re-dumps the original); more
    lines take the indent of the first indented line. Anything else a formatter did is not reproduced:
    json has no round-tripping writer in the standard library, and a hand-written one is not worth it.
    """
    if not text.strip():
        return _DEFAULT_STYLE
    style: dict[str, Any] = {"newline": text.endswith("\n"), "ensure_ascii": text.isascii()}
    body = text.strip()
    if "\n" not in body:
        tight = json.dumps(data, separators=(",", ":"), ensure_ascii=style["ensure_ascii"])
        style["separators"] = (",", ":") if tight == body else (", ", ": ")
        return style
    indented = re.search(r"\n([ \t]+)\S", body)
    style["indent"] = indented.group(1) if indented else 2
    return style


def _write_json(path: Path, data: dict[str, Any], style: dict[str, Any]) -> None:
    # Atomic, so a failed write leaves the user's existing config byte-identical. The temporary file
    # is created 0600; an existing config keeps the mode the user gave it.
    mode = stat.S_IMODE(path.stat().st_mode) if path.exists() else None
    options = {k: v for k, v in style.items() if k != "newline"}
    text = json.dumps(data, **options) + ("\n" if style["newline"] else "")
    state.write_atomic(path, text, mode)


def _merge(host: str, data: dict[str, Any], launcher: Path) -> None:
    (_merge_flat if host == "antigravity" else _merge_nested)(data, host, launcher)


def _build_hook_entry(host: str, launcher: Path) -> dict[str, Any]:
    return {
        "type": "command",
        "command": build_hook_command(host, launcher),
        "timeout": HOOK_TIMEOUT,
    }


def _check_nested_shape(data: dict[str, Any]) -> None:
    """Raise InstallError unless `hooks.Stop`, where present, is a list of groups of hook objects.

    Install and uninstall both check this before changing anything, so neither rewrites a file the
    other would refuse, and a file of the wrong shape is left byte-identical.
    """
    hooks = data.get("hooks", {})
    if not isinstance(hooks, dict) or not isinstance(hooks.get("Stop", []), list):
        raise InstallError("`hooks.Stop` has the wrong shape (expected an object holding a list)")
    for group in hooks.get("Stop", []):
        if not (isinstance(group, dict) and isinstance(group.get("hooks", []), list)):
            raise InstallError("`hooks.Stop` has the wrong shape (expected a list of groups)")
        if "hooks" not in group and "command" in group:
            raise InstallError(
                "`hooks.Stop` has the wrong shape (a flat handler; it belongs in a group's `hooks`)"
            )
        if not all(isinstance(h, dict) for h in group.get("hooks", [])):
            raise InstallError(
                "`hooks.Stop` has the wrong shape (expected hook objects in a group)"
            )
        for hook in group.get("hooks", []):
            # The host would reject these too; rewriting the file around them hides the problem.
            if not all(isinstance(hook.get(key, ""), str) for key in ("type", "command")):
                raise InstallError(
                    "`hooks.Stop` has the wrong shape (a hook's `type` and `command` must be strings)"
                )


def _check_handler(where: str, handler: object) -> None:
    if not isinstance(handler, dict):
        raise InstallError(f"{where} has the wrong shape (expected hook objects)")
    if not all(isinstance(handler.get(key, ""), str) for key in ("type", "command")):
        raise InstallError(
            f"{where} has the wrong shape (a hook's `type` and `command` must be strings)"
        )


def _check_flat_shape(data: dict[str, Any]) -> None:
    """Raise InstallError unless `data` is an object of hook definitions with lists of handlers per event.

    Keys of a definition that are not events (such as `enabled`) are left alone. Tool events may wrap
    handlers as `{"matcher": ..., "hooks": [...]}`; a `Stop` handler with `hooks` is the extra nesting
    that breaks the file, so it is refused rather than rewritten around.
    """
    for name, definition in data.items():
        if not isinstance(definition, dict):
            raise InstallError(f"`{name}` has the wrong shape (expected a hook definition object)")
        for event in _ANTIGRAVITY_EVENTS:
            where = f"`{name}.{event}`"
            handlers = definition.get(event, [])
            if not isinstance(handlers, list):
                raise InstallError(f"{where} has the wrong shape (expected a list)")
            for handler in handlers:
                if event != "Stop" and isinstance(handler, dict) and "hooks" in handler:
                    inner = handler["hooks"]
                    if not isinstance(inner, list):
                        raise InstallError(
                            f"{where} has the wrong shape (expected a list of hooks)"
                        )
                    for hook in inner:
                        _check_handler(where, hook)
                elif event == "Stop" and isinstance(handler, dict) and "hooks" in handler:
                    raise InstallError(
                        f"{where} has the wrong shape (extra `hooks` nesting; Stop is a flat list)"
                    )
                else:
                    _check_handler(where, handler)


def _check_shape(host: str, data: dict[str, Any]) -> None:
    (_check_flat_shape if host == "antigravity" else _check_nested_shape)(data)


def _remove_ours(groups: list[dict[str, Any]]) -> int:
    """Remove our entries from `groups`, and a group only if removing them emptied it; return how many.

    A group the user left empty, or one holding only their own hooks, is theirs and stays as it is.
    """
    removed = 0
    kept = []
    for group in groups:
        entries = group.get("hooks", [])
        kept_hooks = [h for h in entries if not _is_ours(h)]
        if len(kept_hooks) < len(entries):
            removed += len(entries) - len(kept_hooks)
            if not kept_hooks:
                continue
            group["hooks"] = kept_hooks
        kept.append(group)
    groups[:] = kept
    return removed


def _merge_nested(data: dict[str, Any], host: str, launcher: Path) -> None:
    """Claude and Codex: `{"hooks": {"Stop": [{"hooks": [entry]}]}}`."""
    _check_nested_shape(data)
    groups = data.setdefault("hooks", {}).setdefault("Stop", [])
    _remove_ours(groups)
    groups.append({"hooks": [_build_hook_entry(host, launcher)]})


def _merge_flat(data: dict[str, Any], host: str, launcher: Path) -> None:
    """Antigravity: `{"review-loop": {"Stop": [entry]}}`, beside whatever else the file holds."""
    _check_flat_shape(data)
    for definition in data.values():
        # Emptied lists stay: install appends right after, and a second install must give the same bytes.
        stop = definition.get("Stop", [])
        stop[:] = [h for h in stop if not _is_ours(h)]
    data.setdefault("review-loop", {}).setdefault("Stop", []).append(
        _build_hook_entry(host, launcher)
    )


def _remove_ours_flat(data: dict[str, Any]) -> int:
    """Remove our entries from every definition's `Stop`, and a list or definition only if that emptied it."""
    removed = 0
    for name in list(data):
        definition = data[name]
        stop = definition.get("Stop", [])
        kept_hooks = [h for h in stop if not _is_ours(h)]
        if len(kept_hooks) == len(stop):
            continue
        removed += len(stop) - len(kept_hooks)
        if kept_hooks:
            definition["Stop"] = kept_hooks
            continue
        del definition["Stop"]
        if not definition:
            del data[name]
    return removed


def _list_stop_handlers(host: str, data: dict[str, Any]) -> list[object]:
    """Return every Stop handler in a config of the right shape for `host`."""
    if host == "antigravity":
        return [h for definition in data.values() for h in definition.get("Stop", [])]
    return [h for group in data.get("hooks", {}).get("Stop", []) for h in group.get("hooks", [])]


def _holds_our_hook(host: str, path: Path) -> bool:
    """Return whether the config at `path` carries a review-loop Stop hook.

    A config that cannot be read or has the wrong shape counts as not holding one.
    """
    try:
        data = _load_json(path)[0]
        _check_shape(host, data)
    except (OSError, InstallError):
        return False
    return any(_is_ours(h) for h in _list_stop_handlers(host, data))


def find_installed_hosts(base: Path, *, user: bool = False) -> list[str]:
    """Return the hosts whose config under `base` carries a review-loop Stop hook."""
    return [h for h in HOSTS if _holds_our_hook(h, _locate_host_config(h, base, user))]


def install(host: str, base: Path, *, user: bool = False) -> list[str]:
    """Copy the skill under `base`, write the hook config pointing at the copy; return what was done.

    `user` selects the host's user-level locations (`base` is then the home directory).
    """
    # Created before it is locked, because the lock is on the directory. Not recorded: uninstall
    # never removes the base.
    base.mkdir(parents=True, exist_ok=True)
    with _lock_base(base):
        return _install_locked(host, base, user)


def _install_locked(host: str, base: Path, user: bool) -> list[str]:
    real = base.resolve()
    skill_target = _locate_skill_root(host, base, user) / "review-loop"
    path = _locate_host_config(host, base, user)
    record, why = _read_record(base)
    if record is None and why != _MISSING:
        # Overwriting it would forget what an earlier install changed, with nothing to restore from.
        raise InstallError(
            f"cannot install over an unreadable install record ({why}); fix or delete"
            f" {state.locate_install_record(base)}"
        )
    before = copy.deepcopy(record)
    record = record or _make_empty_record()
    _prune_created_dirs(record, real)
    # Merge before copying anything, so a config we cannot merge into leaves the disk untouched.
    data, style = _load_json(path)
    launcher = skill_target / "scripts" / "review-loop.py"
    try:
        _check_shape(host, data)
        already_ours = any(_is_ours(h) for h in _list_stop_handlers(host, data))
        _merge(host, data, launcher)
    except InstallError as exc:
        raise InstallError(f"{path}: {exc}") from exc
    # Written (below) before the config, so a config we changed always has its record. A config that
    # already holds our hook keeps its first record: what is on disk now is not the original any more.
    key = str(_locate_host_config(host, real, user))
    if not already_ours:
        record["configs"][key] = {
            "existed": path.is_file(),
            "original_b64": (
                base64.b64encode(path.read_bytes()).decode("ascii") if path.is_file() else None
            ),
            "launcher": str(launcher),
        }
    elif key in record["configs"]:
        record["configs"][key]["launcher"] = str(launcher)
    created = [
        *_list_missing_dirs(_locate_host_config(host, real, user).parent, real),
        *_list_missing_dirs(_locate_skill_root(host, real, user), real),
    ]
    record["created_dirs"] = sorted({*record["created_dirs"], *map(str, created)})
    done = []
    if skill_target.resolve() != SKILL_DIR.resolve():
        shutil.copytree(
            SKILL_DIR,
            skill_target,
            dirs_exist_ok=True,
            ignore=shutil.ignore_patterns("__pycache__"),
        )
        done.append(f"copied skill to {skill_target}")
    if record != before:
        _write_record(base, record)
    _write_json(path, data, style)
    done.append(f"wrote hook to {path}")
    if host == "codex":
        done.append(CODEX_TRUST_NOTE)
    return done


def _find_first_difference(installed: Path, shipped: Path) -> str:
    """Return the first file (relative path) in which `installed` differs from `shipped`, or "" if none does.

    `__pycache__` is ignored on both sides: install does not copy it and running the copy creates it.
    """

    def list_files(top: Path) -> set[str]:
        return {
            p.relative_to(top).as_posix()
            for p in top.rglob("*")
            if "__pycache__" not in p.relative_to(top).parts and not p.is_dir()
        }

    for name in sorted(list_files(installed) | list_files(shipped)):
        ours, theirs = installed / name, shipped / name
        if not (ours.is_file() and theirs.is_file()) or ours.read_bytes() != theirs.read_bytes():
            return name
    return ""


_MISSING = "missing"


def _make_empty_record() -> dict[str, Any]:
    return {"configs": {}, "created_dirs": []}


def _read_record(base: Path) -> tuple[dict[str, Any] | None, str]:
    """Return the install record for `base` and "", or None and why not (`_MISSING`, or "unreadable: ...")."""
    path = state.locate_install_record(base)
    if not path.is_file():
        return None, _MISSING
    try:
        record = json.loads(read_text(path, ValueError))
        configs, dirs = record["configs"], record["created_dirs"]
        if not (
            isinstance(configs, dict)
            and isinstance(dirs, list)
            and all(isinstance(d, str) for d in dirs)
            and all(
                isinstance(c, dict)
                and isinstance(c.get("existed"), bool)
                and isinstance(c.get("original_b64"), str | None)
                and isinstance(c.get("launcher"), str)
                for c in configs.values()
            )
        ):
            raise ValueError("unexpected contents")
    except (ValueError, KeyError, TypeError) as exc:
        return None, f"unreadable: {exc}"
    return record, ""


def _write_record(base: Path, record: dict[str, Any]) -> None:
    # The temporary file is 0600 and stays so: the record holds the user's whole config, which may
    # hold secrets.
    state.write_atomic(state.locate_install_record(base), json.dumps(record, indent=2))


def _delete_record(base: Path) -> None:
    location = state.locate_install_record(base)
    location.unlink(missing_ok=True)
    # `installs/`, then `review-loop/`, each only when empty; the state home is not ours to remove.
    for directory in (location.parent, location.parent.parent):
        try:
            directory.rmdir()
        except OSError as exc:
            if exc.errno not in (errno.ENOTEMPTY, errno.EEXIST):
                raise
            return  # Not empty: `installs/` may hold another base's record, `review-loop/` other state.


def _list_missing_dirs(directory: Path, base: Path) -> list[Path]:
    """Return `directory` and its parents below `base` that do not exist yet."""
    missing = []
    for d in (directory, *directory.parents):
        if d == base or base not in d.parents:
            break
        if not d.exists():
            missing.append(d)
    return missing


def _prune_created_dirs(record: dict[str, Any], base: Path) -> None:
    """Drop the recorded directories under which nothing install put there is left.

    A repo deleted and created again can have a directory of the same name that the user made; the
    record must not say install created it. What install puts in a directory is a config carrying our
    hook or a skill copy, for any host and either scope. `base` is resolved, like the recorded names.
    """
    placed = []
    for host in HOSTS:
        for user in (False, True):
            config = _locate_host_config(host, base, user)
            if _holds_our_hook(host, config):
                placed.append(config)
            copy_dir = _locate_skill_root(host, base, user) / "review-loop"
            if copy_dir.exists() or copy_dir.is_symlink():
                placed.append(copy_dir)
    record["created_dirs"] = [
        d for d in record["created_dirs"] if any(Path(d) in p.parents for p in placed)
    ]


def _remove_created_dirs(record: dict[str, Any]) -> bool:
    """Remove the recorded directories, deepest first, for as long as they are empty; forget those gone.

    Return whether any was removed.

    `rmdir` refuses a directory with anything in it, so this cannot remove the user's files.
    """
    kept = list(record["created_dirs"])
    removed = False
    for name in sorted(record["created_dirs"], key=lambda n: len(Path(n).parts), reverse=True):
        try:
            Path(name).rmdir()
        except OSError:
            continue
        kept.remove(name)
        removed = True
    record["created_dirs"] = kept
    return removed


def _remove_skill_copy(host: str, base: Path, user: bool, skill_target: Path) -> tuple[str, bool]:
    """Remove the skill copy if no other installed host uses it and it is the shipped skill.

    Return what to tell the user ("" if there is no copy) and whether the copy was removed.
    """
    if not skill_target.exists() and not skill_target.is_symlink():
        return "", False
    if skill_target.resolve() == SKILL_DIR.resolve():
        return f"kept the skill at {skill_target}: it is the shipped skill, not a copy", False
    for other in find_installed_hosts(base, user=user):
        if other != host and _locate_skill_root(other, base, user) / "review-loop" == skill_target:
            return f"kept the skill copy at {skill_target}: host {other} still uses it", False
    if skill_target.is_symlink() or not skill_target.is_dir():
        return f"kept the skill copy at {skill_target}: it is not a plain directory", False
    differing = _find_first_difference(skill_target, SKILL_DIR)
    if differing:
        return (
            f"kept the skill copy at {skill_target}: it differs from the shipped skill ({differing})",
            False,
        )
    shutil.rmtree(skill_target)
    return f"removed the skill copy at {skill_target}", True


def _is_install_result(host: str, data: dict[str, Any], entry: dict[str, Any]) -> bool:
    """Return whether `data` is what install made of the recorded original, so the original can go back."""
    try:
        original = base64.b64decode(entry["original_b64"] or "").decode("utf-8")
        expected: dict[str, Any] = json.loads(original.strip() or "{}")
        _merge(host, expected, Path(entry["launcher"]))
    except (ValueError, InstallError):
        return False
    return expected == data


def _remove_our_hook(host: str, data: dict[str, Any]) -> int:
    """Remove our entries from `data` (a config of the right shape) and return how many."""
    if host == "antigravity":
        return _remove_ours_flat(data)
    hooks = data.get("hooks", {})
    removed = _remove_ours(hooks.get("Stop", []))
    # Only a list or table our removal emptied goes; the user's other keys stay.
    if removed and not hooks["Stop"]:
        del hooks["Stop"]
        if not hooks:
            del data["hooks"]
    return removed


def uninstall(host: str, base: Path, *, user: bool = False) -> list[str]:
    """Reverse `install` for `host`; return what was done and what was kept.

    Uses the install record (see the module docstring). Removes the skill copy unless another installed
    host uses the same directory or it differs from the shipped skill (the user may have edited it); a
    kept copy is reported with the reason. Recorded directories are removed if they are empty.
    """
    if not base.is_dir():
        return [
            f"no review-loop hook found in {_locate_host_config(host, base, user)}; nothing to remove"
        ]
    with _lock_base(base):
        return _uninstall_locked(host, base, user)


def _uninstall_locked(host: str, base: Path, user: bool) -> list[str]:
    real = base.resolve()
    path = _locate_host_config(host, base, user)
    skill_target = _locate_skill_root(host, base, user) / "review-loop"
    # Not written when nothing of ours is there: a rewrite would still reformat the user's file.
    no_hook = f"no review-loop hook found in {path}"
    record, why = _read_record(base)
    before = copy.deepcopy(record)
    if record is not None:
        _prune_created_dirs(record, real)
    key = str(_locate_host_config(host, real, user))
    entry = record["configs"].get(key) if record is not None else None
    if record is not None and not entry:
        why = "it has no entry for this file"
    done = []
    ours = False
    hook_removed = False
    if path.is_file():
        data, style = _load_json(path)
        try:
            _check_shape(host, data)
        except InstallError as exc:
            raise InstallError(f"{path}: {exc}") from exc
        ours = any(_is_ours(h) for h in _list_stop_handlers(host, data))
        if entry and ours:
            if _is_install_result(host, data, entry):
                if entry["existed"]:
                    mode = stat.S_IMODE(path.stat().st_mode)
                    state.write_atomic(path, base64.b64decode(entry["original_b64"]), mode)
                    done.append(f"removed review-loop hook from {path} (restored it as it was)")
                    hook_removed = True
                else:
                    path.unlink()
                    done.append(f"removed {path}, which held only the review-loop hook")
                    hook_removed = True
            else:
                _remove_our_hook(host, data)
                if not entry["existed"] and not data:
                    path.unlink()
                    done.append(f"removed {path}, which held only the review-loop hook")
                    hook_removed = True
                else:
                    _write_json(path, data, style)
                    done.append(f"removed review-loop hook from {path}; your other edits are kept")
                    hook_removed = True
        elif _remove_our_hook(host, data):
            _write_json(path, data, style)
            done.append(f"removed review-loop hook from {path}")
            hook_removed = True
            if not entry:
                done.append(
                    f"kept {path} and the directories install created: no install record to say"
                    f" what install made ({why}; record: {state.locate_install_record(base)})"
                )
    if record is not None and entry:
        del record["configs"][key]
        if not ours:
            done.append(
                f"forgot the install record's entry for {path}: the hook is no longer in it,"
                " so nothing was removed on its strength"
            )
    skill_message, skill_removed = _remove_skill_copy(host, base, user, skill_target)
    if skill_message:
        done.append(skill_message)
    dirs_removed = False
    if record is not None:
        dirs_removed = _remove_created_dirs(record)
        if record != before:
            if record["configs"]:
                _write_record(base, record)
            else:
                _delete_record(base)
    # Said first, but only known now: "nothing to remove" must also cover the skill copy and directories.
    if not hook_removed:
        removed_other = skill_removed or dirs_removed
        done.insert(0, no_hook if removed_other else f"{no_hook}; nothing to remove")
    return done
