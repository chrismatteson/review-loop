# Hosts

One review engine, three thin adapters (`review-loop hook --host <claude|codex|antigravity>`). The hook
reads the host's Stop payload on stdin, runs the review and prints the host's output format.

`review-loop <subcommand>` here is short for `python3 <skill>/scripts/review-loop.py <subcommand>`.

Items marked **unverified** come from documentation summaries or forum reports and have not been
exercised end to end.

## What has been run

Each entry is either **observed**, with the evidence file, or **NOT RUN**, with what was tried, what
is missing and what would make it runnable. The README host table labels follow from this.

| Path | Result |
|---|---|
| Claude Code (hook from the `install claude` subcommand with `--repo <path>`) | **Observed.** A headless `claude -p` author stopped, the Stop hook blocked round 1 with an evidenced finding against the pinned criteria, the author fixed it, and round 2 passed. Evidence: [`evidence/e2e-claude/run3-blocked-then-passed/`](evidence/e2e-claude/README.md) (ledger, reports, transcript), produced by `bench/e2e_claude.py` |
| Claude Code (hook from the plugin's `hooks/hooks.json`) | **Observed.** Installed the way the README says, `claude plugin marketplace add <package path> --scope project` then `claude plugin install` of the plugin from that marketplace, both with `--scope project` (Claude Code 2.1.326, throwaway config dir); `claude plugin details` listed `Hooks (1)  Stop`. A headless Haiku author stopped, the plugin's Stop hook blocked round 1 with the missing `test_mean_empty` (Sonnet judges), the author added the test, and round 2 passed. Repeated in run 5, in run 7 after the rename (commit `91ca6390`), in run 8 on commit `13c240d4` (with judge progress reporting), in run 9 on commit `3c7366a4`, in run 10 on commit `f6dc7214`, in run 11 on commit `8afa7385`, in run 12 on commit `784ee24a`, in run 13 on commit `7560579e` and in run 14 on commit `fd3152a5` (the final code); runs 5, 7, 8, 9, 10, 11, 12, 13 and 14 kept the Stop payload Claude Code sent, and `test_a_stop_payload_recorded_from_live_claude_code_is_handled` replays run 8's. Evidence: [`evidence/e2e-claude/run4-plugin-blocked-then-passed/`, `run5-…`, `run7-…`, `run8-…`, `run9-…`, `run10-…`, `run11-…`, `run12-…`, `run13-…` and `run14-plugin-blocked-then-passed/`](evidence/e2e-claude/README.md). `tests/test_hooks.py::test_plugin_hook_command_blocks_a_documented_claude_stop_payload` runs the bundled command on a payload of only the documented Claude Stop fields (fake engine) |
| Codex CLI | **NOT RUN.** Tried: `codex login status` in this sandbox (codex-cli 0.163.0) prints `Not logged in`. Missing: a Codex login. Runnable once `codex login` succeeds: `review-loop install codex`, trust the hook in `/hooks` (or `--dangerously-bypass-hook-trust`), then a `codex exec` session that stops with unmet criteria. The hook's input and output shapes are covered by tests with payloads written from the Codex documentation, not by a live run |
| Antigravity CLI (`agy`) | **NOT RUN.** Tried: `agy` is not installed in this sandbox. Missing: the CLI and a login. Runnable with `review-loop install antigravity` and an `agy -p` session that stops with unmet criteria |
| Antigravity IDE | **NOT RUN.** Tried: nothing could be started; this sandbox has no desktop session to run an IDE in. Missing: the desktop IDE and a login. Runnable when: a machine with the Antigravity IDE runs a session that stops with unmet criteria and the Stop hook fires. Stop hooks were reported not to fire in IDE 1.107.0 (see below), so it is documented as advisory only |
| Cross-engine reviewer (e.g. Codex reviewing a Claude Code session) | **NOT RUN.** The live Claude Code run used `claude` as its own reviewer (Sonnet), in a fresh process with hooks disabled. Tried: `codex login status` in this sandbox fails. Missing: a logged-in second engine. Runnable as the Claude Code run above with `[reviewer] engine = "codex"` |

## Claude Code

- **Install:** plugin (`/plugin marketplace add chrismatteson/review-loop`, `/plugin install review-loop@review-loop`).
  `hooks/hooks.json` at the plugin root registers the hook; skills in `skills/` are found
  automatically. Plugin names beginning `claude-` are reserved, which is one reason for the name.
  Without the plugin, `review-loop install claude [--user]` writes `.claude/settings.json` hooks and
  copies the skill to `.claude/skills/`.
- **Command:** `python3 "${CLAUDE_PLUGIN_ROOT}/skills/review-loop/scripts/review-loop.py" hook --host claude`,
  `timeout` 3600 (the default of 600 s is shorter than a three-judge review).
- **Stdin:** `session_id`, `transcript_path`, `cwd`, `permission_mode`, `hook_event_name`,
  `stop_hook_active`, `last_assistant_message`, and background task lists.
- **Output:** block is exit 0 with stdout `{"decision":"block","reason":"..."}`; allow is `{}`, or
  `{"systemMessage":"..."}` when the human must be told something (an unreviewed stop, an escalation, a
  pass of an amended task, a judge raised a design conflict or an unverifiable claim). Stdout must be pure JSON. A hook that times out has its output discarded, which allows the stop.
- **Continuation cap:** Claude Code overrides a Stop block after **8 consecutive continuations** and
  ends the turn (the counter resets when the agent calls a tool). Raise it with the environment
  variable `CLAUDE_CODE_STOP_HOOK_BLOCK_CAP`. review-loop keeps its own round counter. When the cap ends a turn, the
  last ledger entry is the block the host overrode and the task stays active; nothing is recorded as
  unreviewed, and the next stop is reviewed as usual. `review-loop status` shows the task.
- **Reviewer engine:** prompt on stdin, reply on stdout; the exact argv is under
  [Reviewer argv](#reviewer-argv). `--bare` is not used: it requires an API key and would break
  subscription logins.
- **Env-var token auth may not reach the reviewer.** A token supplied only through an environment
  variable such as `CLAUDE_CODE_OAUTH_TOKEN` may not be passed on to hook subprocesses, so the reviewer
  `claude -p` fails with "Not logged in". Log in with `claude`'s own login, or set `[reviewer] command` to a
  wrapper that reads the token from a private file (mode 0600) and runs `claude -p ...`. Never put the
  token in `config.toml` or argv.

## Codex CLI

- **Install:** copy `skills/review-loop/` to `~/.agents/skills/` (or `<repo>/.agents/skills/`), then
  `review-loop install codex [--user]`, which writes `.codex/hooks.json` (trusted project) or
  `~/.codex/hooks.json`. Same JSON shape as Claude: `{"hooks":{"Stop":[{"hooks":[{"type":"command",...}]}]}}`.
- **Trust:** Codex does not run new or changed hooks until trusted. Start `codex`, run `/hooks`,
  trust the review-loop hook. The trust is bound to the hook's hash, so re-trust after reinstalling.
  Automation can use `--dangerously-bypass-hook-trust`. Project `.codex/hooks.json` loads only for
  trusted projects.
- **Plugin marketplace:** `codex plugin marketplace add chrismatteson/review-loop` only registers the
  marketplace; `codex plugin add review-loop@review-loop` then installs the skill. Hooks bundled in plugins are not reliably supported in the CLI (**unverified** for the current
  version), so use `review-loop install codex`.
- **Stdin:** `session_id`, `transcript_path` (nullable), `cwd`, `hook_event_name`, `model`,
  `permission_mode`, `turn_id`, `stop_hook_active`, `last_assistant_message` (nullable).
- **Output:** JSON only. Block: `{"decision":"block","reason":"..."}`; Codex turns the reason into a
  continuation prompt. Allow: `{}`, or
  `{"systemMessage":"..."}` for the human (plain text on stdout is invalid for Stop).
- **Timeout:** 3600 s configured (default 600).
- **Reviewer engine:** `codex exec`, prompt on stdin, reply written to a file; the exact argv is
  under [Reviewer argv](#reviewer-argv). `codex login status` must succeed.

## Antigravity (`agy` CLI and IDE)

- **Install:** `review-loop install antigravity [--user]`. Writes `.agents/hooks.json` (or
  `~/.gemini/config/hooks.json`) and copies the skill to `.agents/skills/` (global:
  `~/.gemini/config/skills/`). `agy plugin install <git-url>` exists but its plugin schema is
  **unverified**, so it is not a documented install path.
- **Schema differs from Claude and Codex.** Top-level keys are hook names and `Stop` is a **flat**
  array of handlers. Extra nesting reportedly breaks the whole file silently:

  ```json
  {"review-loop":{"Stop":[{"type":"command","command":"python3 /path/to/skills/review-loop/scripts/review-loop.py hook --host antigravity","timeout":3600}]}}
  ```
- **What install checks and keeps:** before writing or copying anything, install and uninstall check
  the file: a top-level object of hook definitions, each an object whose event keys (`SessionStart`,
  `PreToolUse`, `PostToolUse`, `PreInvocation`, `PostInvocation`, `Stop`) hold lists of handler objects
  with string `type` and `command`. A file of another shape, or a `Stop` handler wrapped in `hooks`,
  is refused with a one-line message naming the file, and is left as it is. Other keys in a definition
  (such as `enabled`) and other events (`PreToolUse` with `matcher` and `hooks`) are accepted. An entry
  is ours only when its command runs this launcher: install removes ours from every definition's
  `Stop` and adds one to the `review-loop` object; uninstall restores the file install recorded byte for byte, or deletes it if install created it; if the file was edited since (or has no record), it removes ours and deletes only the lists
  and definitions that removal emptied, and deletes the file only if install created it and `{}` is left. A `review-loop` object the user wrote keeps its other contents.
- **Stdin (camelCase):** `conversationId`, `workspacePaths`, `transcriptPath`, `modelName`,
  `hookEventName`, `cwd`, plus for Stop `executionNum`, `terminationReason`, `fullyIdle`,
  `continuationActive`. `continuationActive` is the loop guard.
- **Output:** `{"decision":"continue","reason":"..."}` keeps the agent working with the reason
  injected; anything else lets it stop. Exit-code semantics are undocumented, so only JSON is used. There is no
  message field, so what the human must be told (unreviewed, escalated, a pass of an amended task, a judge raised a design conflict or an unverifiable claim) goes
  to stderr.
- **Timeout:** default 30 s is far too short; the installer sets 3600 (maximum **unverified**).
- **Known bug:** Stop and PostToolUse hooks in `.agents/hooks.json` were reported never to fire in
  Antigravity IDE 1.107.0
  (https://discuss.ai.google.dev/t/stop-and-posttooluse-hooks-in-agents-hooks-json-never-fire-antigravity-ide-1-107-0-windows/178288).
  A Google reply asked the reporter to update and send logs; no confirmed fix. Treat IDE enforcement
  as advisory: the skill instructs the agent to run `review-loop review --host <claude|codex|antigravity>` and paste the result. CLI
  behaviour in print mode is reported to fire project hooks (**unverified**).
- **Reviewer engine:** `agy -p` with a short instruction naming a prompt file, and the same prompt on
  stdin (see [Reviewer argv](#reviewer-argv)). The prompt is never an argv element, because the OS
  caps one at 128 KiB. Neither route is verified against a real `agy`; best effort. If `agy` reads
  neither, the reply has no verdict and the review is undecided, never a pass.

## Reviewer argv

Each judge runs one of these, exactly (from `Engine.build_argv` in `engines.py`). `MODEL` is
`[reviewer] model`; without one, the model flag and its value are left out. `SNAPSHOT` is the
review's snapshot clone and the working directory; `REPLY_FILE` is a file in a private temporary
directory that codex writes its reply to; agy reads `prompt.md` from the same directory (shown
above as a bare name).

```
claude -p --output-format text --permission-mode bypassPermissions --settings '{"disableAllHooks":true}' --model MODEL
codex exec -s workspace-write --ephemeral --disable hooks --skip-git-repo-check -C SNAPSHOT -o REPLY_FILE -m MODEL -
agy -p 'Read the review prompt in prompt.md and follow it.'
```

Why the reviewer gets these permissions:

- **It runs in a throwaway snapshot, not your repo.** Before the judges start, review-loop clones the
  work into a private directory under its state directory (never inside the repo), runs every judge
  there, and deletes the clone afterwards. Anything a judge writes is thrown away and never reaches
  your working tree.
- **It has to run things to give evidence.** A blocking finding needs runnable evidence (a command
  and its output), so the judge must run the tests and tools unattended. Nobody is there to approve
  a permission prompt, and a prompt would hang the review. So claude runs with
  `--permission-mode bypassPermissions`, and codex with `-s workspace-write`: its sandbox lets it
  write only inside `-C SNAPSHOT`. `--skip-git-repo-check` lets codex work in the snapshot whatever
  its git state, and `--ephemeral` keeps the session out of codex's history. claude's bypass is not
  a sandbox: its working directory is the snapshot, but a judge could still write elsewhere with an
  absolute path. Use a codex reviewer, or a sandboxed `[reviewer] command`, where that matters.
- **It must not review itself.** `--settings '{"disableAllHooks":true}'` and `--disable hooks` turn
  off the reviewer's own hooks, so the Stop hook does not fire inside a judge (see
  [Recursion guards](#recursion-guards)).
- **It uses your login, not an API key.** `ANTHROPIC_API_KEY`, `ANTHROPIC_AUTH_TOKEN`,
  `OPENAI_API_KEY`, `CODEX_API_KEY`, `GEMINI_API_KEY` and `GOOGLE_API_KEY` are removed from every
  reviewer's environment, so a key left in your shell does not switch the reviewer to API billing.

A custom engine (`[reviewer] command`) runs its argv as given, with the same working directory and
environment.

## Recursion guards

The reviewer is itself an agent CLI that could trigger the hook. Three guards:

1. review-loop sets `REVIEW_LOOP_REVIEWER=1` on every reviewer process, and `review-loop hook` exits with an
   allow immediately when it sees it.
2. Claude reviewers run with `disableAllHooks`; Codex reviewers with `--disable hooks`.
3. Claude's `stop_hook_active` and Antigravity's `continuationActive` are used in one place: the second
   stop in a row without a pin is allowed (recorded as unreviewed) instead of blocked again. They never
   skip the review of a pinned task: a fix must be reviewed again. The round cap and convergence rule bound the loop.

## Disabling for one run

Set `REVIEW_LOOP_REVIEWER=1` in the environment, or `review-loop reset` to drop the task. Remove the
hook with `review-loop uninstall <host>`, which touches only review-loop's entries in the host config
(deleting the file if nothing else is left) and removes the skill copy install made, unless another
installed host uses it or it differs from the shipped skill.
