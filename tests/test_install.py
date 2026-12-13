"""Installing and uninstalling the Stop hook per host."""

import fcntl
import hashlib
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import threading
from typing import Any

import pytest
from review_loop import install
from review_loop.cli import main

SETTINGS = {
    "claude": ".claude/settings.json",
    "codex": ".codex/hooks.json",
    "antigravity": ".agents/hooks.json",
}


def read(base, host):
    return json.loads((base / SETTINGS[host]).read_text())


def read_command(entry):
    return entry["command"]


@pytest.mark.parametrize("host", ["claude", "codex"])
def test_nested_hosts_get_a_stop_hook_pointing_at_the_installed_launcher(tmp_path, host):
    install.install(host, tmp_path)
    [group] = read(tmp_path, host)["hooks"]["Stop"]
    [entry] = group["hooks"]
    skills = ".claude/skills" if host == "claude" else ".agents/skills"
    assert entry["type"] == "command" and entry["timeout"] == 3600
    assert (
        entry["command"]
        == f"python3 {tmp_path / skills / 'review-loop/scripts/review-loop.py'} hook --host {host}"
    )
    assert (tmp_path / skills / "review-loop/scripts/review-loop.py").is_file()


def test_antigravity_gets_the_flat_schema(tmp_path):
    install.install("antigravity", tmp_path)
    data = read(tmp_path, "antigravity")
    [entry] = data["review-loop"]["Stop"]
    assert list(data) == ["review-loop"] and entry["type"] == "command" and entry["timeout"] == 3600
    assert entry["command"].endswith("scripts/review-loop.py hook --host antigravity")


@pytest.mark.parametrize("host", ["claude", "codex", "antigravity"])
def test_install_is_idempotent_byte_for_byte(tmp_path, host):
    install.install(host, tmp_path)
    first = (tmp_path / SETTINGS[host]).read_bytes()
    install.install(host, tmp_path)
    assert (tmp_path / SETTINGS[host]).read_bytes() == first


MINE = {"type": "command", "command": "echo mine"}
# A config holding a user's own Stop hook and other keys, in each host's format.
USER_CONFIG: dict[str, dict[str, Any]] = {
    "claude": {
        "model": "opus",
        "permissions": {"allow": ["Bash(ls)"]},
        "hooks": {"Stop": [{"hooks": [MINE]}], "PreToolUse": []},
    },
    "codex": {
        "model": "opus",
        "permissions": {"allow": ["Bash(ls)"]},
        "hooks": {"Stop": [{"hooks": [MINE]}], "PreToolUse": []},
    },
    "antigravity": {"mine": {"enabled": False, "Stop": [MINE], "PreToolUse": []}, "other": {}},
}
assert set(USER_CONFIG) == set(install.HOSTS)


def list_stop_commands(host, data):
    handlers = install._list_stop_handlers(host, data)
    return [str(h["command"]) for h in handlers if isinstance(h, dict)]


@pytest.mark.parametrize("host", USER_CONFIG)
def test_install_preserves_other_keys_and_hooks(tmp_path, host):
    path = tmp_path / SETTINGS[host]
    path.parent.mkdir()
    path.write_text(json.dumps(USER_CONFIG[host]))
    install.install(host, tmp_path)
    install.install(host, tmp_path)
    data = read(tmp_path, host)
    commands = list_stop_commands(host, data)
    assert (
        commands[0] == "echo mine" and len(commands) == 2 and f"hook --host {host}" in commands[1]
    )
    for key, value in USER_CONFIG[host].items():
        if key in ("hooks", "mine"):
            continue
        assert data[key] == value
    if host == "antigravity":
        assert data["mine"] == USER_CONFIG[host]["mine"]
    else:
        assert data["hooks"]["PreToolUse"] == []


@pytest.mark.parametrize("host", USER_CONFIG)
def test_uninstall_removes_only_ours(tmp_path, host):
    path = tmp_path / SETTINGS[host]
    path.parent.mkdir()
    path.write_text(json.dumps(USER_CONFIG[host]))
    install.install(host, tmp_path)
    install.uninstall(host, tmp_path)
    assert read(tmp_path, host) == USER_CONFIG[host]


def test_install_moves_our_entry_out_of_another_definition_in_antigravity(tmp_path):
    path = tmp_path / SETTINGS["antigravity"]
    path.parent.mkdir()
    install.install("antigravity", tmp_path)
    data = read(tmp_path, "antigravity")
    path.write_text(json.dumps({"moved": data["review-loop"]}))
    install.install("antigravity", tmp_path)
    data = read(tmp_path, "antigravity")
    assert len(list_stop_commands("antigravity", data)) == 1 and data["review-loop"]["Stop"]
    install.uninstall("antigravity", tmp_path)
    assert read(tmp_path, "antigravity") == {"moved": {"Stop": []}}


def test_antigravity_uninstall_keeps_the_users_object_that_shares_our_name(tmp_path):
    path = tmp_path / SETTINGS["antigravity"]
    path.parent.mkdir()
    original = {"review-loop": {"enabled": False, "Stop": [MINE], "PreToolUse": []}}
    path.write_text(json.dumps(original))
    install.install("antigravity", tmp_path)
    assert read(tmp_path, "antigravity")["review-loop"]["enabled"] is False
    install.uninstall("antigravity", tmp_path)
    assert read(tmp_path, "antigravity") == original


@pytest.mark.parametrize("host", ["claude", "codex", "antigravity"])
def test_uninstall_after_install_leaves_no_hook(tmp_path, host):
    install.install(host, tmp_path)
    install.uninstall(host, tmp_path)
    assert not (tmp_path / SETTINGS[host]).exists()


def test_uninstall_without_a_config_is_a_noop(tmp_path):
    assert "nothing to remove" in install.uninstall("codex", tmp_path)[0]


def test_codex_install_prints_the_trust_step(tmp_path):
    assert any("/hooks" in line for line in install.install("codex", tmp_path))


def test_install_cli_uses_repo_or_user_scope(h, tmp_path, capsys):
    assert main(["install", "claude", "--repo", str(h.root)]) == 0
    assert (h.root / ".claude/settings.json").is_file()
    assert main(["install", "antigravity", "--user"]) == 0
    assert (tmp_path / "home/.gemini/config/hooks.json").is_file()
    assert (tmp_path / "home/.gemini/config/skills/review-loop/SKILL.md").is_file()
    assert main(["uninstall", "claude", "--repo", str(h.root)]) == 0
    assert not (h.root / ".claude/settings.json").exists()


def test_installed_launcher_runs_with_system_python(tmp_path):
    install.install("claude", tmp_path)
    launcher = tmp_path / ".claude/skills/review-loop/scripts/review-loop.py"
    result = subprocess.run(
        [sys.executable, str(launcher), "--version"], capture_output=True, text=True
    )
    assert result.returncode == 0 and result.stdout.startswith("review-loop ")


def test_user_install_needs_no_repository(tmp_path, monkeypatch):
    outside = tmp_path / "not-a-repo"
    outside.mkdir()
    monkeypatch.chdir(outside)
    assert main(["install", "claude", "--user"]) == 0
    assert (tmp_path / "home/.claude/settings.json").is_file()
    assert install.find_installed_hosts(tmp_path / "home", user=True) == ["claude"]


@pytest.mark.parametrize("host", ["claude", "codex", "antigravity"])
@pytest.mark.parametrize("content", ['{"permissions": {"allow": []}}', "{}", "  \n"])
def test_uninstall_without_our_hook_is_a_noop_and_repeatable(tmp_path, host, content):
    path = tmp_path / SETTINGS[host]
    path.parent.mkdir(parents=True)
    path.write_text(content)
    for _ in range(2):
        [line] = install.uninstall(host, tmp_path)
        assert "nothing to remove" in line
    assert path.read_text() == content


def test_second_uninstall_after_install_is_a_noop(tmp_path):
    install.install("claude", tmp_path)
    install.uninstall("claude", tmp_path)
    assert "nothing to remove" in install.uninstall("claude", tmp_path)[0]


NESTED_REFUSED = [
    "{not json",
    "[]",
    '{"hooks": {"Stop": "oops"}}',
    '{"hooks": []}',
    '{"hooks": {"Stop": [1]}}',
    '{"hooks": {"Stop": [{"hooks": [5]}]}}',
    '{"hooks": {"Stop": [{"hooks": "x"}]}}',
    '{"hooks": {"Stop": [{"hooks": [{"type": "command", "command": 5}]}]}}',
    '{"hooks": {"Stop": [{"hooks": [{"type": ["command"], "command": "x"}]}]}}',
    '{"hooks": {"Stop": [{"type": "command", "command": "echo mine"}]}}',
]
REFUSED = {
    "claude": NESTED_REFUSED,
    "codex": NESTED_REFUSED,
    "antigravity": [
        "{",
        "[]",
        '{"hooks":{"Stop":"oops"}}',
        '{"other":5}',
        '{"hooks":{"Stop":[{"hooks":[{"type":"command","command":"echo mine"}]}]}}',
        '{"review-loop":"mine"}',
        '{"review-loop":{"Stop":"oops"}}',
        '{"mine":{"Stop":[1]}}',
        '{"mine":{"Stop":[{"type":"command","command":5}]}}',
        '{"mine":{"PreToolUse":"oops"}}',
    ],
}
assert set(REFUSED) == set(install.HOSTS)


@pytest.mark.parametrize("command", ["install", "uninstall"])
@pytest.mark.parametrize(
    ("host", "content"), [(h, c) for h, cases in REFUSED.items() for c in cases]
)
def test_unusable_config_file_is_a_clean_error_and_untouched(
    tmp_path, capsys, command, host, content
):
    path = tmp_path / SETTINGS[host]
    path.parent.mkdir(parents=True)
    path.write_text(content)
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    assert main([command, host, "--repo", str(tmp_path)]) == 2
    err = capsys.readouterr().err
    assert err.startswith(f"review-loop: {path}") and len(err.splitlines()) == 1
    assert "Traceback" not in err
    assert path.read_text() == content
    assert not (tmp_path / ".claude/skills").exists()
    assert not (tmp_path / ".agents/skills").exists()


@pytest.mark.parametrize("command", ["install", "uninstall", "status"])
@pytest.mark.parametrize("host", SETTINGS)
def test_non_utf8_settings_file_is_a_clean_error_and_untouched(tmp_path, capsys, command, host):
    path = tmp_path / SETTINGS[host]
    path.parent.mkdir(parents=True)
    content = b'{"a": "\xff"}'
    path.write_bytes(content)
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    code = main([command, *([] if command == "status" else [host]), "--repo", str(tmp_path)])
    err = capsys.readouterr().err
    if command != "status":  # status lists the hosts it can read and skips this one
        assert code == 2 and err.startswith(f"review-loop: {path}") and len(err.splitlines()) == 1
    assert "Traceback" not in err
    assert path.read_bytes() == content


def test_whitespace_only_settings_file_is_treated_as_empty(tmp_path):
    path = tmp_path / SETTINGS["claude"]
    path.parent.mkdir(parents=True)
    path.write_text("\n")
    install.install("claude", tmp_path)
    assert "Stop" in read(tmp_path, "claude")["hooks"]


def test_failed_write_leaves_the_settings_file_byte_identical(tmp_path, monkeypatch):
    path = tmp_path / SETTINGS["claude"]
    path.parent.mkdir(parents=True)
    original = b'{"model": "opus",\n "hooks": {}}'
    path.write_bytes(original)

    def fail(*args):
        raise OSError("disk full")

    monkeypatch.setattr(os, "replace", fail)
    with pytest.raises(OSError, match="disk full"):
        install.install("claude", tmp_path)
    assert path.read_bytes() == original
    # No temporary file is left beside it either.
    assert sorted(p.name for p in path.parent.iterdir()) == ["settings.json", "skills"]


def test_install_keeps_the_settings_file_mode(tmp_path):
    path = tmp_path / SETTINGS["claude"]
    path.parent.mkdir(parents=True)
    path.write_text("{}")
    path.chmod(0o640)
    install.install("claude", tmp_path)
    assert stat.S_IMODE(path.stat().st_mode) == 0o640


def test_uninstall_keeps_a_user_group_left_empty(tmp_path):
    path = tmp_path / SETTINGS["claude"]
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps({"hooks": {"Stop": [{"matcher": "keep", "hooks": []}]}}))
    install.install("claude", tmp_path)
    assert install.uninstall("claude", tmp_path)[0].startswith("removed review-loop hook")
    assert read(tmp_path, "claude") == {"hooks": {"Stop": [{"matcher": "keep", "hooks": []}]}}


def test_install_keeps_a_user_group_left_empty(tmp_path):
    path = tmp_path / SETTINGS["claude"]
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps({"hooks": {"Stop": [{"matcher": "keep", "hooks": []}]}}))
    install.install("claude", tmp_path)
    groups = read(tmp_path, "claude")["hooks"]["Stop"]
    assert groups[0] == {"matcher": "keep", "hooks": []} and len(groups) == 2


def test_uninstall_keeps_a_group_with_the_users_hook_beside_ours(tmp_path):
    path = tmp_path / SETTINGS["claude"]
    path.parent.mkdir(parents=True)
    install.install("claude", tmp_path)
    data = read(tmp_path, "claude")
    data["hooks"]["Stop"][0]["hooks"].append({"type": "command", "command": "echo mine"})
    path.write_text(json.dumps(data))
    install.uninstall("claude", tmp_path)
    assert read(tmp_path, "claude") == {
        "hooks": {"Stop": [{"hooks": [{"type": "command", "command": "echo mine"}]}]}
    }


@pytest.mark.parametrize("host", ["claude", "codex", "antigravity"])
def test_uninstall_with_nothing_of_ours_says_so_and_does_not_rewrite(tmp_path, host):
    path = tmp_path / SETTINGS[host]
    path.parent.mkdir(parents=True)
    content = {
        "claude": '{"hooks":{"Stop":[{"matcher":"keep","hooks":[{"type":"command","command":"x"}]}]}}',
        "antigravity": '{"mine":{"Stop":[{"type":"command","command":"x"}]}}',
    }[host if host == "antigravity" else "claude"]
    path.write_text(content)
    before = path.stat().st_mtime_ns
    [line] = install.uninstall(host, tmp_path)
    assert "no review-loop hook found" in line
    assert path.read_text() == content and path.stat().st_mtime_ns == before


# Layouts a formatter or an editor makes, as bytes; each host gets the one of its own format.
BYTE_LAYOUTS = {
    "compact": (b'{"model":"opus","hooks":{"PreToolUse":[]}}', b'{"mine":{"PreToolUse":[]}}'),
    "compact-spaced": (
        b'{"model": "opus", "hooks": {"PreToolUse": []}}\n',
        b'{"mine": {"PreToolUse": []}}\n',
    ),
    "indent-4": (
        '{\n    "model": "opus",\n    "env": {\n        "A": "\u00e9"\n    }\n}\n'.encode(),
        '{\n    "mine": {\n        "enabled": false,\n        "note": "\u00e9"\n    }\n}\n'.encode(),
    ),
    "tabs-no-newline": (
        b'{\n\t"model": "opus"\n}',
        b'{\n\t"mine": {\n\t\t"enabled": true\n\t}\n}',
    ),
    "prettier": (
        b'{\n  "permissions": { "allow": ["Bash(ls)"] },\n  "hooks": {\n'
        b'    "Stop": [{ "hooks": [{ "type": "command", "command": "echo mine" }] }]\n  }\n}\n',
        b'{\n  "mine": { "enabled": false, "Stop": [{ "type": "command", "command": "echo mine" }] }\n}\n',
    ),
    "crlf": (b'{\r\n  "model": "opus"\r\n}\r\n', b'{\r\n  "mine": {}\r\n}\r\n'),
    "empty-file": (b"", b""),
    "empty-object": (b"{}", b"{}"),
    "empty-hooks": (b'{"hooks": {}}', b"{}\n"),
    "empty-stop": (b'{"hooks":{"Stop":[]}}', b'{"mine":{"Stop":[]}}'),
    "non-ascii-and-escape": (
        '{"name": "caf\u00e9 \\u00fc", "esc": "\\u0041"}\n'.encode(),
        '{"mine": {"note": "caf\u00e9 \\u00fc"}}\n'.encode(),
    ),
}


@pytest.mark.parametrize("layout", BYTE_LAYOUTS)
@pytest.mark.parametrize("host", ["claude", "codex", "antigravity"])
def test_install_then_uninstall_restores_the_file_byte_for_byte(tmp_path, host, layout):
    """The user's layout survives: a reformat of their settings is a diff they did not make."""
    original = BYTE_LAYOUTS[layout][host == "antigravity"]
    path = tmp_path / SETTINGS[host]
    path.parent.mkdir(parents=True)
    path.write_bytes(original)
    install.install(host, tmp_path)
    installed = path.read_bytes()
    assert installed != original and b"review-loop.py" in installed
    if original.strip():
        # Install keeps the layout: a one-line file stays one line, a multi-line one multi-line.
        assert (b"\n" in installed.strip()) == (b"\n" in original.strip())
    install.uninstall(host, tmp_path)
    assert path.read_bytes() == original


@pytest.mark.parametrize(
    "command",
    [
        "python3 '/p/skills/review-loop/scripts/review-loop.py' hook --host claude",
        "python3 \\'/p/skills/review-loop/scripts/review-loop.py\\' hook --host claude",
    ],
    ids=["shell-quoted", "json-escaped"],
)
def test_one_matcher_recognises_our_hook_in_both_quoting_forms(command):
    assert install._is_ours({"type": "command", "command": command})
    assert install._is_our_command(json.dumps({"command": command}))
    assert not install._is_ours({"type": "command", "command": "python3 other.py hook --host x"})


ACCEPTED = {
    "claude": [
        '{"model":"opus","hooks":{"Stop":[{"hooks":[{"type":"command","command":"echo mine"}]}]}}'
    ],
    "codex": ['{"hooks":{"Stop":[{"matcher":"keep","hooks":[]}]}}'],
    "antigravity": [
        '{"mine":{"enabled":false,"Stop":[{"type":"command","command":"echo mine","timeout":30}]}}',
        '{"mine":{"PreToolUse":[{"matcher":"x","hooks":[{"type":"command","command":"echo"}]}]}}',
        '{"review-loop":{"Stop":[{"type":"command","command":"echo mine"}],"PreToolUse":[]}}',
    ],
}
assert set(ACCEPTED) == set(install.HOSTS)


@pytest.mark.parametrize(
    ("host", "content"), [(h, c) for h, cases in ACCEPTED.items() for c in cases]
)
def test_valid_config_survives_install_twice_and_uninstall_byte_for_byte(tmp_path, host, content):
    path = tmp_path / SETTINGS[host]
    path.parent.mkdir(parents=True)
    path.write_text(content)
    install.install(host, tmp_path)
    first = path.read_bytes()
    install.install(host, tmp_path)
    assert path.read_bytes() == first
    install.uninstall(host, tmp_path)
    assert path.read_text() == content


def test_status_ignores_our_command_text_outside_a_hook(h, capsys):
    path = h.root / SETTINGS["claude"]
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps({"env": {"NOTE": "run scripts/review-loop.py hook --host claude"}}))
    assert install.find_installed_hosts(h.root) == []
    main(["status", "--repo", str(h.root)])
    assert "hook installed (repo): none" in capsys.readouterr().out


def test_status_ignores_a_wrong_shaped_antigravity_file(tmp_path):
    path = tmp_path / SETTINGS["antigravity"]
    path.parent.mkdir(parents=True)
    path.write_text(
        json.dumps(
            {
                "hooks": {
                    "Stop": [
                        {"hooks": [{"command": "scripts/review-loop.py hook --host antigravity"}]}
                    ]
                }
            }
        )
    )
    assert install.find_installed_hosts(tmp_path) == []


SKILL_ROOTS = {
    "claude": ".claude/skills",
    "codex": ".agents/skills",
    "antigravity": ".agents/skills",
}


@pytest.mark.parametrize("host", SETTINGS)
def test_uninstall_removes_an_unmodified_skill_copy_and_the_dirs_install_made(tmp_path, host):
    base = tmp_path / "base"
    base.mkdir()
    install.install(host, base)
    lines = install.uninstall(host, base)
    skill = base / SKILL_ROOTS[host] / "review-loop"
    assert f"removed the skill copy at {skill}" in lines
    assert list(base.iterdir()) == []


def test_uninstall_ignores_pycache_in_the_skill_copy(tmp_path):
    install.install("claude", tmp_path)
    cache = tmp_path / ".claude/skills/review-loop/scripts/review_loop/__pycache__"
    cache.mkdir()
    (cache / "x.pyc").write_bytes(b"\0")
    install.uninstall("claude", tmp_path)
    assert not (tmp_path / ".claude").exists()


def test_uninstall_keeps_the_dirs_that_hold_the_users_files(tmp_path):
    install.install("claude", tmp_path)
    (tmp_path / ".claude/commands").mkdir()
    (tmp_path / ".claude/commands/mine.md").write_text("x")
    (tmp_path / ".claude/skills/other").mkdir()
    install.uninstall("claude", tmp_path)
    assert (tmp_path / ".claude/commands/mine.md").is_file()
    assert (tmp_path / ".claude/skills/other").is_dir()
    assert not (tmp_path / ".claude/skills/review-loop").exists()


def test_uninstall_keeps_an_empty_dir_it_did_not_touch(tmp_path):
    (tmp_path / ".codex").mkdir()
    assert "nothing to remove" in install.uninstall("codex", tmp_path)[0]
    assert (tmp_path / ".codex").is_dir()


def test_uninstall_keeps_the_skill_copy_while_another_host_uses_it(tmp_path):
    # Codex and Antigravity share `.agents/skills/review-loop`.
    install.install("codex", tmp_path)
    install.install("antigravity", tmp_path)
    skill = tmp_path / ".agents/skills/review-loop"
    lines = install.uninstall("codex", tmp_path)
    assert f"kept the skill copy at {skill}: host antigravity still uses it" in lines
    assert (skill / "SKILL.md").is_file()
    lines = install.uninstall("antigravity", tmp_path)
    assert f"removed the skill copy at {skill}" in lines
    assert not (tmp_path / ".agents").exists()


def test_uninstall_keeps_a_modified_skill_copy_and_says_which_file(tmp_path):
    install.install("claude", tmp_path)
    skill = tmp_path / ".claude/skills/review-loop"
    (skill / "SKILL.md").write_text("mine\n")
    lines = install.uninstall("claude", tmp_path)
    assert f"kept the skill copy at {skill}: it differs from the shipped skill (SKILL.md)" in lines
    assert (skill / "SKILL.md").read_text() == "mine\n"
    assert not (tmp_path / ".claude/settings.json").exists()


@pytest.mark.parametrize("change", ["add", "delete"])
def test_uninstall_keeps_a_skill_copy_with_an_added_or_missing_file(tmp_path, change):
    install.install("claude", tmp_path)
    skill = tmp_path / ".claude/skills/review-loop"
    if change == "add":
        (skill / "notes.txt").write_text("x")
    else:
        (skill / "SKILL.md").unlink()
    [*_, last] = install.uninstall("claude", tmp_path)
    assert last.startswith(f"kept the skill copy at {skill}: it differs")
    assert skill.is_dir()


def test_uninstall_never_deletes_the_shipped_skill(monkeypatch, tmp_path):
    shipped = tmp_path / "shipped"
    shutil.copytree(install.SKILL_DIR, shipped, ignore=shutil.ignore_patterns("__pycache__"))
    monkeypatch.setattr(install, "SKILL_DIR", shipped)
    base = tmp_path / "base"
    (base / ".claude/skills").mkdir(parents=True)
    (base / ".claude/skills/review-loop").symlink_to(shipped)
    install.install("claude", base)
    lines = install.uninstall("claude", base)
    assert any("it is the shipped skill" in line for line in lines)
    assert (shipped / "SKILL.md").is_file()


def run_cli(*args, cwd=None):
    launcher = install.SKILL_DIR / "scripts/review-loop.py"
    return subprocess.run(
        [sys.executable, str(launcher), *args], capture_output=True, text=True, cwd=cwd
    )


def make_repo(tmp_path):
    root = tmp_path / "r"
    root.mkdir()
    subprocess.run(["git", "init", "-q", str(root)], check=True)
    return root


def list_install_records(tmp_path):
    return sorted((tmp_path / "home/state").rglob("*.json"))


def snapshot_tree(*roots):
    """Every path under `roots` with its mtime and a hash of its bytes: any change shows up."""
    return {
        str(p): (
            p.stat().st_mtime_ns,
            hashlib.sha256(p.read_bytes()).hexdigest() if p.is_file() else "",
        )
        for root in roots
        if root.exists()
        for p in (root, *root.rglob("*"))
    }


@pytest.mark.parametrize("host", SETTINGS)
@pytest.mark.parametrize("content", [b"{}", b"", b'{"hooks": {}}', b'{"hooks":{"Stop":[]}}'])
def test_uninstall_keeps_a_config_install_did_not_create(tmp_path, host, content):
    path = tmp_path / SETTINGS[host]
    path.parent.mkdir(parents=True)
    path.write_bytes(content)
    install.install(host, tmp_path)
    lines = install.uninstall(host, tmp_path)
    assert path.read_bytes() == content
    assert not any("held only" in line for line in lines)


def test_uninstall_says_the_config_held_only_our_hook_when_install_made_it(tmp_path):
    install.install("claude", tmp_path)
    lines = install.uninstall("claude", tmp_path)
    assert any("held only the review-loop hook" in line for line in lines)


@pytest.mark.parametrize(
    ("host", "dirs"),
    [("claude", [".claude/skills"]), ("codex", [".agents"]), ("antigravity", [".agents"])],
)
def test_uninstall_keeps_empty_dirs_the_user_made_before_install(tmp_path, host, dirs):
    for d in dirs:
        (tmp_path / d).mkdir(parents=True)
    (tmp_path / ".agents").mkdir(exist_ok=True)
    install.install(host, tmp_path)
    install.uninstall(host, tmp_path)
    for d in dirs:
        assert (tmp_path / d).is_dir()


def test_uninstall_keeps_the_dir_the_user_made_but_removes_the_one_install_made(tmp_path):
    (tmp_path / ".claude").mkdir()
    install.install("claude", tmp_path)
    install.uninstall("claude", tmp_path)
    assert (tmp_path / ".claude").is_dir() and list((tmp_path / ".claude").iterdir()) == []


def test_codex_and_antigravity_uninstalled_in_reverse_order_leave_no_agents_dir(tmp_path):
    base = tmp_path / "base"
    base.mkdir()
    install.install("codex", base)
    install.install("antigravity", base)
    install.uninstall("antigravity", base)
    install.uninstall("codex", base)
    assert list(base.iterdir()) == []


@pytest.mark.parametrize("host", ["claude", "codex", "antigravity"])
def test_uninstall_after_the_user_edited_the_config_removes_only_our_hook(tmp_path, host):
    path = tmp_path / SETTINGS[host]
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps(USER_CONFIG[host]))
    install.install(host, tmp_path)
    data = read(tmp_path, host)
    data["added_later"] = {"x": 1}
    path.write_text(json.dumps(data))
    install.uninstall(host, tmp_path)
    assert read(tmp_path, host) == {**USER_CONFIG[host], "added_later": {"x": 1}}


@pytest.mark.parametrize("host", ["claude", "codex", "antigravity"])
def test_uninstall_keeps_a_file_install_created_when_the_user_edited_it(tmp_path, host):
    install.install(host, tmp_path)
    path = tmp_path / SETTINGS[host]
    data = read(tmp_path, host)
    data["added_later"] = {"x": 1}
    path.write_text(json.dumps(data))
    install.uninstall(host, tmp_path)
    assert read(tmp_path, host) == {"added_later": {"x": 1}}
    assert list_install_records(tmp_path) == []


@pytest.mark.parametrize("host", ["claude", "codex", "antigravity"])
def test_uninstall_without_the_record_removes_the_hook_and_deletes_nothing(tmp_path, host):
    install.install(host, tmp_path)
    for record in list_install_records(tmp_path):
        record.unlink()
    lines = install.uninstall(host, tmp_path)
    path = tmp_path / SETTINGS[host]
    assert path.is_file() and not install._list_stop_handlers(host, read(tmp_path, host))
    assert (tmp_path / SKILL_ROOTS[host]).is_dir()
    assert any("no install record" in line and "missing" in line for line in lines)
    assert not any("held only" in line for line in lines)


def test_uninstall_with_an_unreadable_record_says_so_and_deletes_nothing(tmp_path):
    install.install("claude", tmp_path)
    [record] = list_install_records(tmp_path)
    record.write_text("{not json")
    lines = install.uninstall("claude", tmp_path)
    assert any("unreadable" in line for line in lines)
    assert (tmp_path / SETTINGS["claude"]).is_file()
    assert record.read_text() == "{not json"


def test_the_last_uninstall_leaves_no_record_and_a_second_changes_nothing(tmp_path):
    base = tmp_path / "base"
    base.mkdir()
    install.install("claude", base)
    install.install("codex", base)
    assert len(list_install_records(tmp_path)) == 1
    install.uninstall("claude", base)
    assert len(list_install_records(tmp_path)) == 1
    install.uninstall("codex", base)
    assert (
        list_install_records(tmp_path) == []
        and not (tmp_path / "home/state/review-loop/installs").exists()
    )
    before = snapshot_tree(base, tmp_path / "home")
    for host in ("claude", "codex"):
        assert "nothing to remove" in install.uninstall(host, base)[0]
    assert snapshot_tree(base, tmp_path / "home") == before


def test_install_record_is_private_and_keyed_by_config_path(tmp_path):
    install.install("claude", tmp_path)
    [record] = list_install_records(tmp_path)
    assert stat.S_IMODE(record.stat().st_mode) == 0o600
    assert list(json.loads(record.read_text())["configs"]) == [str(tmp_path / SETTINGS["claude"])]


def test_install_creates_no_per_repo_state_dir(h):
    from review_loop import state

    install.install("claude", h.root)
    assert not state.locate_state_dir(h.root).exists()


def test_reset_after_install_leaves_the_record_and_uninstall_restores(h):
    original = b'{ "model": "opus" }\r\n'
    path = h.root / SETTINGS["claude"]
    path.parent.mkdir()
    path.write_bytes(original)
    install.install("claude", h.root)
    h.pin()
    assert main(["reset", "--repo", str(h.root)]) == 0
    assert len(list_install_records(h.tmp)) == 1
    install.uninstall("claude", h.root)
    assert path.read_bytes() == original


def test_reinstall_keeps_the_first_record_and_a_fresh_one_after_the_hook_was_removed(tmp_path):
    path = tmp_path / SETTINGS["claude"]
    path.parent.mkdir()
    path.write_bytes(b'{ "a": 1 }\n')
    install.install("claude", tmp_path)
    install.install("claude", tmp_path)
    install.uninstall("claude", tmp_path)
    assert path.read_bytes() == b'{ "a": 1 }\n'
    install.install("claude", tmp_path)
    path.write_bytes(b'{ "b": 2 }\n')
    install.install("claude", tmp_path)
    install.uninstall("claude", tmp_path)
    assert path.read_bytes() == b'{ "b": 2 }\n'


def test_user_and_repo_installs_do_not_share_a_record_entry(h, tmp_path):
    assert main(["install", "claude", "--repo", str(h.root)]) == 0
    assert main(["install", "claude", "--user"]) == 0
    assert main(["uninstall", "claude", "--user"]) == 0
    assert (h.root / SETTINGS["claude"]).is_file()
    assert main(["uninstall", "claude", "--repo", str(h.root)]) == 0
    assert not (h.root / ".claude").exists()


CLI_CASES = {
    "prettier-claude": (
        "claude",
        b'{\n  "permissions": { "allow": ["Bash(ls)"] },\n  "hooks": {\n'
        b'    "Stop": [{ "hooks": [{ "type": "command", "command": "echo mine" }] }]\n  }\n}\n',
    ),
    "crlf-claude": ("claude", b'{\r\n  "model": "opus"\r\n}\r\n'),
    "prettier-codex": (
        "codex",
        b'{\n  "hooks": {\n    "Stop": [{ "hooks": [{ "type": "command", "command": "x" }] }]\n  }\n}\n',
    ),
}


@pytest.mark.parametrize("case", CLI_CASES)
def test_cli_install_then_uninstall_restores_the_file_byte_for_byte(tmp_path, case):
    host, original = CLI_CASES[case]
    root = make_repo(tmp_path)
    path = root / SETTINGS[host]
    path.parent.mkdir()
    path.write_bytes(original)
    for command in ("install", "uninstall"):
        result = run_cli(command, host, "--repo", str(root))
        assert result.returncode == 0, result.stderr
    assert path.read_bytes() == original


def remake_repo(root):
    """Delete the repo and create it again, as a user re-cloning does; the install record outlives it."""
    shutil.rmtree(root)
    root.mkdir()
    subprocess.run(["git", "init", "-q", str(root)], check=True)


def test_reinstall_over_a_stale_record_keeps_the_dir_the_user_made(tmp_path):
    root = make_repo(tmp_path)
    install.install("claude", root)
    remake_repo(root)
    (root / ".claude").mkdir()
    install.install("claude", root)
    install.uninstall("claude", root)
    assert (root / ".claude").is_dir()


def test_uninstall_with_only_a_stale_record_removes_nothing(tmp_path):
    root = make_repo(tmp_path)
    install.install("claude", root)
    remake_repo(root)
    (root / ".claude/skills").mkdir(parents=True)
    before = snapshot_tree(root)
    lines = install.uninstall("claude", root)
    assert snapshot_tree(root) == before
    assert "nothing to remove" in lines[0]
    assert any("forgot" in line for line in lines[1:])
    assert list_install_records(tmp_path) == []
    home = snapshot_tree(root, tmp_path / "home")
    assert "nothing to remove" in install.uninstall("claude", root)[0]
    assert snapshot_tree(root, tmp_path / "home") == home


def test_uninstall_leaves_dirs_named_by_another_hosts_stale_entry(tmp_path):
    root = make_repo(tmp_path)
    install.install("claude", root)
    install.install("codex", root)
    remake_repo(root)
    install.install("claude", root)
    (root / ".codex").mkdir()
    (root / ".agents").mkdir()
    install.uninstall("claude", root)
    assert (root / ".codex").is_dir() and (root / ".agents").is_dir()


def test_two_installs_at_once_both_keep_their_record_entry(tmp_path, monkeypatch):
    root = make_repo(tmp_path)
    real_copytree = shutil.copytree
    release = threading.Event()
    first = threading.Event()

    def copytree(*args, **kwargs):
        # copytree recurses through this name too; only the first call (the claude install) waits.
        if not first.is_set():
            first.set()
            release.wait(timeout=5)
        return real_copytree(*args, **kwargs)

    monkeypatch.setattr(shutil, "copytree", copytree)
    claude = threading.Thread(target=install.install, args=("claude", root))
    codex = threading.Thread(target=install.install, args=("codex", root))
    claude.start()
    assert first.wait(timeout=5)
    codex.start()
    codex.join(timeout=1)
    release.set()
    claude.join(timeout=5)
    codex.join(timeout=5)
    [record] = list_install_records(tmp_path)
    assert len(json.loads(record.read_text())["configs"]) == 2


def test_install_gives_up_on_a_held_lock_and_changes_nothing(tmp_path, monkeypatch):
    root = make_repo(tmp_path)
    monkeypatch.setattr(install, "LOCK_WAIT", 0.2)
    before = snapshot_tree(root, tmp_path / "home")
    fd = os.open(root, os.O_RDONLY)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        with pytest.raises(install.InstallError, match="still changing"):
            install.install("claude", root)
        with pytest.raises(install.InstallError, match="still changing"):
            install.uninstall("claude", root)
    finally:
        os.close(fd)
    assert snapshot_tree(root, tmp_path / "home") == before


def test_install_refuses_an_unreadable_record_and_changes_nothing(tmp_path, capsys):
    root = make_repo(tmp_path)
    install.install("claude", root)
    [record] = list_install_records(tmp_path)
    record.write_text("{not json")
    before = snapshot_tree(root, tmp_path / "home")
    with pytest.raises(install.InstallError, match=re.escape(str(record))):
        install.install("codex", root)
    assert main(["install", "codex", "--repo", str(root)]) == 2
    assert str(record) in capsys.readouterr().err
    assert snapshot_tree(root, tmp_path / "home") == before


def test_install_through_a_symlinked_base_uninstalls_through_the_real_one(tmp_path):
    real = tmp_path / "real"
    real.mkdir()
    link = tmp_path / "link"
    link.symlink_to(real)
    original = b'{\r\n  "model": "opus"\r\n}\r\n'
    path = real / SETTINGS["claude"]
    path.parent.mkdir()
    path.write_bytes(original)
    install.install("claude", link)
    install.uninstall("claude", real)
    assert path.read_bytes() == original
    assert list_install_records(tmp_path) == []


def test_uninstall_says_nothing_to_remove_only_when_nothing_was_removed(tmp_path):
    install.install("claude", tmp_path)
    (tmp_path / SETTINGS["claude"]).write_text('{"model": "x"}')
    lines = install.uninstall("claude", tmp_path)
    assert "nothing to remove" not in lines[0]
    assert any("removed the skill copy" in line for line in lines[1:])
    before = snapshot_tree(tmp_path)
    [line] = install.uninstall("claude", tmp_path)
    assert "nothing to remove" in line
    assert snapshot_tree(tmp_path) == before


def test_the_last_uninstall_leaves_no_review_loop_state_dir(tmp_path, monkeypatch):
    state_home = tmp_path / "xdg"
    state_home.mkdir()
    monkeypatch.setenv("XDG_STATE_HOME", str(state_home))
    base = tmp_path / "repo"
    base.mkdir()
    install.install("claude", base)
    install.uninstall("claude", base)
    assert state_home.is_dir() and list(state_home.iterdir()) == []
