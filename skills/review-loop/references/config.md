# Configuration

Config is TOML, merged in this order (later wins, key by key):

1. built-in defaults
2. user: `$XDG_CONFIG_HOME/review-loop/config.toml` (default `~/.config/review-loop/config.toml`)
3. repo: `<repo>/.review-loop/config.toml`

Both files are pinned with the task (`review-loop pin`), like the criteria: reviews use the pinned
text, and editing, creating or deleting either one afterwards blocks until `review-loop pin --amend`. The
user layer is pinned too because the agent runs as you and can write `~/.config` as easily as the repo.

git's content-conversion setup is pinned the same way: every `filter.*` entry in any git config scope
(repo, global, system, but not `git -c`), the `core.attributesFile` value, the global attributes file
(`core.attributesFile`, or `$XDG_CONFIG_HOME/git/attributes` when unset) and `.git/info/attributes`.
Adding, removing or changing any of them after the pin blocks until it is undone or accepted with
`review-loop pin --amend --reason ...`, because a clean filter active during a `git add` can make git
record an edited file as unchanged. A filter already there at the pin (Git LFS) does not block. A task whose pin lacks the setup counts it as empty, so a repo with a
filter blocks once until amended.

review-loop is enabled for a repo when `.review-loop/` exists, or when the user config sets
`[gate] enforce = "always"`. `review-loop init` writes a starter repo config.

## Keys

### `[gate]` (mechanical checks, no model spend)

| Key | Default | Meaning |
|---|---|---|
| `enforce` | `"repo"` | `"repo"`: only repos with `.review-loop/`. `"always"`: every git repo (user config) |
| `checks` | `[]` | Commands run in the repo root before any judge, e.g. `["pytest -q", "ruff check ."]`. Each is split with `shlex` and run **without a shell**, so pipes and `&&` do not work; wrap in a script if needed. A failure blocks with the output tail as evidence |
| `check_timeout` | `900` | Seconds per check command (at least 1) |
| `require_commit` | `false` | When true, uncommitted changes to tracked files block |

Besides `checks`, the gate always blocks when a pinned file or the git filter/attributes setup changed
since the pin, a tracked file is edited while hidden from git (skip-worktree/assume-unchanged), a test was deleted, skipped or weakened
against the base, or a git-ignored file is one that test tooling loads by name: `conftest.py`,
`pytest.ini`, `.pytest.ini`, `tox.ini`, `setup.cfg`, `pyproject.toml`, `noxfile.py`,
`sitecustomize.py`, `usercustomize.py` or `*.pth` (no judge sees an ignored file, but the checks run
with it). Files inside an ignored directory, such as `.venv/`, do not count.

Gate failures bounce the agent without calling a judge, do not count as a round, and escalate after
5 bounces.

### `[review]`

| Key | Default | Meaning |
|---|---|---|
| `max_rounds` | `8` | Rounds before escalation (at least 1). Up to 2 extra rounds are granted at the cap if scores are still improving: one at a time, and only when the latest round had fewer blocking findings than the round before |
| `judges` | `["completeness", "correctness", "craft"]` | Which judges run, in parallel. At least one, each named once, from these three |
| `craft_blocking` | `"must-rule"` | Craft findings block only when they cite a MUST rule and carry evidence. Other values: `"always"`, `"never"` |
| `deadline` | `3000` | Seconds for one whole review, waiting for another review of the repo included (1 to `3300`: the installed hook timeout of `3600` minus 60 s for an extension command and 240 s to wrap up). Reaching it kills the reviewers and counts as a review that could not run |

A review that could not run (reviewer crash or timeout, no verdict, `deadline` reached) does not count
as a round; three in a row escalate.

### `[reviewer]`

| Key | Default | Meaning |
|---|---|---|
| `engine` | `"auto"` | `"auto"`, `"claude"`, `"codex"`, `"antigravity"`, `"custom"` (needs `command`). Auto picks an installed engine different from the host agent's, falling back to the same engine in a fresh process |
| `model` | unset | Model name passed to the engine CLI with its own model flag |
| `timeout` | `1200` | Seconds per judge (at least 1) |
| `command` | unset | Argv list for a custom reviewer; prompt on stdin, reply on stdout. Wins over `engine`, whatever it is set to (even a named engine). It runs in the review's snapshot clone with `REVIEW_LOOP_REVIEWER=1` set |

No API keys are read. Engines use whatever login the CLI already has, and `ANTHROPIC_API_KEY`,
`ANTHROPIC_AUTH_TOKEN`, `OPENAI_API_KEY`, `CODEX_API_KEY`, `GEMINI_API_KEY` and `GOOGLE_API_KEY` are
removed from the reviewer's environment, so a key in your shell cannot switch it to API billing.

Each judge runs one of these, in the review's snapshot clone (`SNAPSHOT`, also its working
directory). `REPLY_FILE` is a file in a private temporary directory that codex writes its reply to.
For agy, `-p` names a prompt file beside it (shown here as a bare name), and the same prompt is sent on stdin. No
prompt is ever an argv element: the OS caps one at 128 KiB. `MODEL` is `model`; without one, the model flag and its value are left out:

```
claude -p --output-format text --permission-mode bypassPermissions --settings '{"disableAllHooks":true}' --model MODEL
codex exec -s workspace-write --ephemeral --disable hooks --skip-git-repo-check -C SNAPSHOT -o REPLY_FILE -m MODEL -
agy -p 'Read the review prompt in prompt.md and follow it.'
```

Permission prompts are bypassed (claude) or the sandbox allows writes in the snapshot only (codex)
because the judge must run tests unattended to give evidence, and the snapshot is a throwaway clone
outside the repo that is deleted after the review. claude's bypass is not a sandbox: a judge could
still write outside the snapshot through an absolute path; use codex or a sandboxed `command` where
that matters.
Hooks are off in the reviewer (`--settings` for claude, `--disable hooks` for codex) so it never
reviews itself; the other flags make the CLI run unattended in the snapshot.

### `[hooks]` (extension commands)

| Key | Default | Meaning |
|---|---|---|
| `on_pass`, `on_block`, `on_escalate` | unset | Argv lists. The outcome JSON is written to stdin. Run once per verdict, from the hook and from `review`, after the review ends, with their own 60 s timeout. Failure is logged to stderr and never changes the verdict |

### `[standards]`

| Key | Default | Meaning |
|---|---|---|
| `packs` | `["default"]` | Built-in pack names or paths (relative to the config file). A path may be a directory: its `*.toml` and `*.md` files are the pack (not recursive). A pack that is not there is an error |
| `extend` | `true` | `false`: this layer replaces the inherited pack list instead of adding to it |
| `disable` | `[]` | Rule IDs (`ENG-009`, any version) or `ID@version` to turn off |
| `[[standards.rule]]` | none | Inline rules, same schema as pack rules |

See `standards-format.md`.

The pack files the repo and user configs name are pinned with the task, like the criteria: reviews read
the pinned text, and editing, emptying or deleting one without `review-loop pin --amend` blocks.

### Environment

| Variable | Meaning |
|---|---|
| `REVIEW_LOOP_STATE_DIR` | Overrides the state directory (default `$XDG_STATE_HOME/review-loop/<repo hash>`, i.e. `~/.local/state/...`). State is never written inside the repo |
| `REVIEW_LOOP_REVIEWER` | Set by review-loop on reviewer processes. When set, the hook allows immediately (recursion guard) |

## Example `.review-loop/config.toml`

```toml
[gate]
checks = ["python3 -m pytest -q", "ruff check ."]
check_timeout = 600
require_commit = true

[review]
max_rounds = 6

[reviewer]
engine = "auto"
timeout = 900

[hooks]
on_escalate = ["python3", "scripts/notify.py"]

[standards]
packs = ["default", "standards/team.toml"]
disable = ["ENG-009"]
```
