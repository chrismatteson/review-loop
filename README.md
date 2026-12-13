# review-loop

Coding agents declare "done" early. review-loop turns "done" into a claim that is checked against the
diff by an independent reviewer before the agent is allowed to stop.

When the agent tries to finish, a Stop hook runs a review: a mechanical gate (your checks, no
weakened tests), then three judges (completeness, correctness, craft) on a different installed agent
CLI, in a throwaway copy of the work. Findings must cite evidence. If something blocking is found the
agent is sent back to fix it, until the review passes or the problem is escalated to you with a
recommendation.

Runtime is Python 3.11+ standard library only. No API keys: the reviewer uses the login your CLI
already has.

## Quickstart (about 60 seconds)

Requirements: `python3` 3.11+, `git`, and at least one of the `claude`, `codex` or `agy` CLIs
(two different ones is better; see [reviewer engine](#reviewer-engine)).

The name `review-loop` and the repository `chrismatteson/review-loop` are decided; the repository is
not published yet (the owner publishes it). Other projects share the name, so see [docs/naming.md](docs/naming.md) for
the collisions and the suggested disambiguators.

In these docs, `review-loop <subcommand>` is short for `python3 <skill>/scripts/review-loop.py <subcommand>`,
where `<skill>` is the installed skill directory; nothing is put on your `PATH`.

Exit codes of the commands whose code matters: 0 pass, 1 block (or could not finish), 2 usage or
runtime error (a bad invocation, or git, the engine, state or I/O failed: nothing was decided),
3 escalated. When an agent runs `review-loop review` by hand it names its own host with
`--host <claude|codex|antigravity>` (default `claude`), because the host picks the reviewer engine.

### Claude Code

```
/plugin marketplace add chrismatteson/review-loop
/plugin install review-loop@review-loop
```

From a shell, the same install is `claude plugin marketplace add <source>` (`chrismatteson/review-loop`,
or the path of a local copy) then `claude plugin install review-loop@review-loop` (add `--scope project` to both to enable it in one
repo only). A local-path install copies the whole directory into the plugin cache, including a
`.venv` or any other untracked files, so install from a clean clone. Without the plugin,
`review-loop install claude [--user]` writes the same Stop hook into `.claude/settings.json`.

The plugin ships the skill and the Stop hook. Then, in your repo, ask the agent to start a task; it
creates `.review-loop/` and writes the criteria (the skill tells it how). Or do it yourself:
`python3 <skill>/scripts/review-loop.py init`.

### Codex

```
git clone https://github.com/chrismatteson/review-loop
mkdir -p ~/.agents/skills && cp -r review-loop/skills/review-loop ~/.agents/skills/
python3 ~/.agents/skills/review-loop/scripts/review-loop.py install codex
```

Then start `codex`, open `/hooks` and **trust the review-loop hook**. Codex skips new or changed hooks
until you do. (Plugin marketplace: `codex plugin marketplace add chrismatteson/review-loop` only registers
the marketplace; `codex plugin add review-loop@review-loop` then installs the skill, and only the
skill. Bundled plugin hooks are not reliably supported in the CLI, so the hook always comes from
`review-loop install codex`.)

### Antigravity

```
git clone https://github.com/chrismatteson/review-loop
python3 review-loop/skills/review-loop/scripts/review-loop.py install antigravity
```

**Antigravity CLI (`agy`): enforced per documentation, not verified here. Antigravity IDE: advisory
only.** Stop hooks have been reported not to fire in the Antigravity IDE
([forum report](https://discuss.ai.google.dev/t/stop-and-posttooluse-hooks-in-agents-hooks-json-never-fire-antigravity-ide-1-107-0-windows/178288)),
with no confirmed fix. In the IDE the skill therefore tells the agent to run `review-loop review --host antigravity` itself and paste
the result before declaring done. That is a request, not enforcement.

### Uninstall

`review-loop uninstall <host> [--user]` reverses `review-loop install <host>` (the same `--user` and
`--repo` as install):

- **Removes** the hook entries whose command runs review-loop's launcher, and nothing else in the host
  config. `install` first records, outside the repo (`$XDG_STATE_HOME/review-loop/installs/`), whether
  the config existed and its exact bytes, and which directories it created. If the config is still what
  install made of it, `uninstall` writes those bytes back (any layout, line endings, an empty file or
  `{}` come back exactly) or deletes the file if install created it. If you edited the config in
  between, your edits are kept and only our entries are removed, and the file is rewritten in its
  nearest layout (compact or indented), not necessarily byte for byte. With no record (a hook you wrote
  by hand, or the record deleted) our entries are removed the same way, and no config file or created
  directory is deleted; the output says the record was missing.
- **Removes** the skill copy install made (`.claude/skills/review-loop`, `.agents/skills/review-loop`,
  or `.gemini/config/skills/review-loop` for Antigravity with `--user`), and then the directories install
  created, if they are empty; directories you made before install stay.
- **Keeps** the skill copy, and says why, when another installed host still uses the same directory
  (Codex and Antigravity share `.agents/skills`) or when it differs from the shipped skill, so edits you
  made are not lost (`__pycache__` is ignored). It never deletes the skill it runs from.
- **Keeps** review-loop's state (the task and the ledger), `.review-loop/` in the repo and the plugin
  install. `review-loop reset` clears the state; `claude plugin uninstall` removes the plugin.

### Every repo

Repos opt in by having a `.review-loop/` directory (`review-loop init` creates one). The agent follows
`skills/review-loop/SKILL.md`: write `.review-loop/CRITERIA.md`, run `review-loop pin`, do the work, stop.

## How a review works

1. **Gate (no model).** Criteria, repo and user config, brief and their standards packs unchanged since
   pinning; no tracked file edited while hidden from git (skip-worktree/assume-unchanged); no
   git-ignored file that test tooling loads by name (`conftest.py`, `pytest.ini`, `.pytest.ini`,
   `tox.ini`, `setup.cfg`, `pyproject.toml`, `noxfile.py`, `sitecustomize.py`, `usercustomize.py`,
   `*.pth`; files inside an ignored directory such as `.venv/` do not count); your
   `[gate] checks` pass; no test deleted, skipped or weakened against the base. Failures bounce the agent immediately and cost
   nothing.
2. **Three judges.** Completeness (is every criterion met?), correctness (does it work, does it break
   anything?), craft (your standards). They run in parallel on another engine, each in its own
   throwaway clone of the work as it is on disk, and may run commands.
3. **Evidence rule.** A finding blocks only if it carries evidence (`path:line`, or a command and its
   output). Citations are verified against the reviewed tree; unresolvable ones are demoted to
   advisory.
4. **Rounds.** Blocking findings go back to the agent as the reason it may not stop. Up to
   `max_rounds` (default 8).
5. **Convergence and escalation.** If the number of blocking findings is not falling, or the same
   finding keeps recurring, the gate stops looping and escalates: the agent stops, tells you what is
   failing, and a report with a recommendation is written. Unchanged work that already passed is not
   reviewed again.

The hook fails open, never silently: a review that fails on its environment (I/O, git, the engine,
corrupt state), a stop on an escalated task, and a second stop without a pinned task are allowed, recorded
in the ledger ("unreviewed" or "escalated") and shown to you (a `systemMessage` on Claude Code and Codex,
stderr on Antigravity). Only a repo that has not opted in, or one with no task and no changes, gets a
silent pass. A bug in review-loop itself is not swallowed: the hook exits 1 with a traceback. Claude Code
documents that as a non-blocking error; Codex and Antigravity do not say what a crashing Stop hook does.
A file the agent can fix (config, standards pack, judge list) that does not load blocks with a finding
naming the error, so the agent fixes it instead of the gate switching itself off.

A pass or an escalation of a task amended since its pin (`review-loop pin --amend`, which the agent can
run) is not silent either: it tells you each amendment's reason and what it changed (criteria, config
tables, brief, packs), as a `systemMessage` on Claude Code and Codex and on stderr on Antigravity. So is
one where a judge raised a design conflict (an objection to what an earlier round required) or a claim it
could not verify from the review copy: neither blocks, both are listed for you (bounded, with the rest in
`reports/`), and each judge's full reply is kept in `reports/round-N.<judge>.md`.

### Threat model

Defended: the agent under review acting through its repo and git. Editing the pinned criteria, config
or packs, deleting or skipping tests, hiding edits from git (skip-worktree, assume-unchanged, an
fsmonitor, a clean filter that hands git the committed text, including one active while the edit is
`git add`ed and removed again before the stop, an external diff or textconv driver), an
ignored `conftest.py` or other file that test tooling loads, or committing after `review-loop reset`
cannot make a stop pass without a review. review-loop runs git with every configured filter driver
replaced by `cat` (this needs git 2.31 or later), so it compares the bytes on disk. Neutralizing
alone does not cover a filter combined with git's stat cache: git rereads a file only when its size
or timestamps changed, so an edit `git add`ed while a hiding filter was active is recorded as clean.
So `pin` also records git's filter and attributes setup (every `filter.*` entry in the repo, global
and system config, `core.attributesFile`, the global attributes file and `.git/info/attributes`), and
any change to it blocks the stop, and keeps a pass from being reused, until it is undone or accepted
with `review-loop pin --amend`. A filter present at the pin, such as Git LFS, does not block. And
because a hiding filter can be removed again before the stop, after the edit is `git add`ed, every stop
also compares every tracked file's bytes on disk with the base without git's stat cache: in a
throwaway index, so the user's `.git/index` is never written. That hashes the whole tree on each stop,
which takes time on a large repo. Files that carry a filter attribute at the stop are left out of that
comparison, since their stored form (an LFS pointer) is not their bytes on disk; their filter setup is
the pinned one.

Not defended:

- **A filter accepted by `pin --amend`, or a pinned one a file is routed through.** A hiding filter
  accepted with `pin --amend` (which the agent can run) hides edits from then on; the amendment and
  its diff are in the ledger and shown to you with the pass. An edit to a file that carries a filter
  attribute at the stop is seen only when git rereads the file, so an agent that points a file at a
  pinned filter, such as LFS, could hide a staged edit to it. That takes a `.gitattributes` change,
  which the judges see.
- **Ignored directories.** An ignored directory is skipped as a whole, so a `conftest.py` inside an
  ignored directory that the checks collect from does not block. Skipping is what keeps a virtualenv's
  site-packages from blocking every stop.
- **Line-ending conversion.** The `text`/`eol` attributes and `core.autocrlf` still apply, so an edit
  that only adds or removes carriage returns before line feeds is not seen.
- **A tracked symlink is reviewed as the link.** Its target is not followed, so editing a file outside
  the repo that a tracked symlink points at is not seen.
- **A repo-local git setting that makes git fail** (for example `core.worktree` pointing elsewhere).
  Every git failure is an environment failure, which allows the stop. That is visible, a
  `systemMessage` and an `unreviewed` ledger entry, but not prevented.

Not prevented, but visible: an agent that runs arbitrary commands as your user can edit review-loop's
state directory or uninstall the hook. That shows as a ledger entry, a `systemMessage` or a missing
review, not as a review that passed.

The judges run with `bypassPermissions` (Claude Code) or `workspace-write` (Codex) in a throwaway clone
of the work, as your user, so they can read anything your user can, such as the session transcript.

### Limits that end a turn

Every loop is bounded, and each bound ends in a recorded outcome, never a silent pass:

| Bound | Value | What happens when it is reached |
|---|---|---|
| `[review] max_rounds` | 8 rounds (+ up to 2 if still improving: fewer blocking findings than the round before) | Escalates to you with a report and a recommendation |
| Gate bounces (failed check, broken config, edited criteria) | 5 in a row | The fifth escalates instead of blocking |
| No pinned task | 1 block | The second stop in a row is allowed, recorded as unreviewed |
| Reviewer could not run | 3 in a row | Escalates ("fix the reviewer first") |
| `[review] deadline` | 3000 s per review | At most 3300 s. The reviewers are killed and the turn is blocked as a review that could not run (3 in a row escalate). A stop still waiting for another review of the repo at the deadline is allowed, recorded as unreviewed |
| Hook timeout, set by `review-loop install` and `hooks/hooks.json` | 3600 s | The host kills the hook and allows the stop. One budget keeps the review inside it: deadline (at most 3300 s) + 60 s for an `[hooks]` extension command + 240 s to wrap up (kill the reviewers, write the ledger) = 3600 s |
| Claude Code's Stop-block cap | 8 consecutive blocks | Claude Code ends the turn itself (`CLAUDE_CODE_STOP_HOOK_BLOCK_CAP` raises it); the next stop is reviewed again |

`[gate] check_timeout` (900 s per check) and `[reviewer] timeout` (1200 s per judge) bound each step
inside the deadline. A review that hits the deadline is never a pass: it is in the ledger, shown to
you, and the next stop reviews the work again.

## Configuration

Repo `.review-loop/config.toml`, user `~/.config/review-loop/config.toml`:

```toml
[gate]
checks = ["python3 -m pytest -q"]

[review]
max_rounds = 8

[reviewer]
engine = "auto"
```

Every key is in [`skills/review-loop/references/config.md`](skills/review-loop/references/config.md).
State (ledger, pinned criteria, reports) lives outside the repo, under `~/.local/state/review-loop/`.

## Standards

Judges apply a set of versioned rules. An optional default pack
([`default.toml`](skills/review-loop/references/standards/default.toml), ported from the flyte-agent-factory
workspace standards) is on by default. You can replace it, add a team pack, or disable a single rule,
per user or per repo, and factory-format markdown standards load unchanged. See
[`standards-format.md`](skills/review-loop/references/standards-format.md) and run
`review-loop standards` to see what applies to a repo.

### Optional packs

These ship with the skill but are off until you list them. They combine with each other and with your own
packs, and `disable` works on their rules like any other:

```toml
# .review-loop/config.toml
[standards]
packs = ["default", "brand-baseline", "demo", "media"]   # keeps the default pack and adds three
```

| Pack | Rules | For | Tools its checks need |
|---|---|---|---|
| [`ux`](skills/review-loop/references/standards/ux.toml) | UX-001..UX-022 | anything a person uses or reads: apps, reports, CLIs, docs sites | python3 for the audience, walkthrough, CLI and text reading-level checks; **node, Playwright and Chromium** for the render check and for reading level on pages (`npm install --no-save playwright && npx playwright install chromium`). See [`ux-product.md`](skills/review-loop/references/ux-product.md) |
| [`terraform`](skills/review-loop/references/standards/terraform.toml) | TF-001..TF-012 | Terraform modules and roots | **terraform** and **tflint**: `brew install terraform tflint`, or install Terraform from the HashiCorp apt repository and tflint with `curl -s https://raw.githubusercontent.com/terraform-linters/tflint/master/install_linux.sh \| bash`; the tflint config is [`references/configs/tflint.hcl`](skills/review-loop/references/configs/tflint.hcl) |
| [`brand-baseline`](skills/review-loop/references/standards/brand-baseline.toml) | BR-001..BR-010 | customer-facing visuals: UI, docs sites, slides, reports, videos | python3. Your brand goes in `.review-loop/brand.toml` (copy the [template](skills/review-loop/references/brand/brand.toml)); blank fields fall back to neutral defaults, and `brand_check.py` reports what is missing |
| [`demo`](skills/review-loop/references/standards/demo.toml) | DEMO-001..DEMO-009 | product demos, pattern or showcase | none beyond running the demo |
| [`media`](skills/review-loop/references/standards/media.toml) | MEDIA-001..MEDIA-005 | demo videos and narrated media | **ffmpeg and ffprobe**: `sudo apt-get install ffmpeg` or `brew install ffmpeg`. Without them `media_check.py` exits 127 and every check is `SKIP ... not run:`, which is not a pass |

Rule IDs, levels and versions are kept from the flyte-agent-factory standards where a rule is ported, and
each pack's header comment lists the rules it rewords or drops. DEMO-008, DEMO-009 and MEDIA-001..MEDIA-005
have no counterpart in the factory standards. They are new, written from the factory's demo-package checks
and recording guidance, and their headers mark them as new.

**Demo videos with no brand and no custom voice.** The media pack falls back in a fixed order. With no
brand file it uses the neutral defaults. For voice it uses your configured voice if you have one, otherwise
the best text-to-speech voice your own tools provide (macOS `say`, `piper`, `espeak-ng`, ffmpeg's `flite`).
If none of those exists, it uses a real music file or silence, and the manifest says why. One command checks
the result: `python3 <skill>/scripts/checks/media_check.py demo/<name>/<name>.mp4 --manifest
demo/<name>/assets/manifest.json`. It runs 12 checks (`container`, `size`, `resolution`, `manifest`, `loudness`, `true-peak`, `line-spread`, `black`, `freeze`, `title-frame`, `end-frame`, `audio-silent`): the container and codec, a picture at least 720 px on its shorter side, exactly one video stream and at most one audio stream (captions and chapters are welcome), that every manifest path exists,
loudness (-16 LUFS integrated, true peak at most -1.5 dBTP, at most 3 LU between narration lines), black and
frozen frames, and that the title and end frames are on brand. The loudness bars are measured on the encoded
file, so set the levels with `python3 <skill>/scripts/checks/media_normalise.py <name>.mp4 <name>.mp4`, on each
narration line and on the finished video: it renders, measures what it wrote and corrects until the file is
inside the bars while it keeps the picture, caption tracks, chapters and tags (it refuses a video with several audio tracks), and `media_check.py` prints that command when `loudness` or `true-peak` fails. A SKIP says why: `not run:` (no manifest, tool missing) verified nothing, while
`not applicable:` (silent on purpose, no narration) means the check does not apply. The manifest is a JSON object
with `audience`, `subject`, `voice` (`source` user, default-tts or none, `name`, `reason`, required unless the
source is user), `command` (the exact ffmpeg composite command), `music` (a path or null) and `sections`, a list of
`{"slide": path, "voiceover": path or null}`; paths are relative to the directory holding the video, and
`media_check.py --help` prints the format. [`docs/examples/demo-video/`](docs/examples/demo-video/) builds a complete demo
package this way, using ffmpeg only.

## Reviewer engine

`engine = "auto"` picks an installed engine **different from the host agent**, because a second model
has different blind spots (preference: Claude host reviews with Codex, Codex with Claude, Antigravity
with Claude). If only one engine is installed it reviews with that, in a fresh process with fresh
context. Engines use your existing subscription login; review-loop never reads or requires an API key.
Reviewer processes run with hooks disabled and `REVIEW_LOOP_REVIEWER=1` set, so they cannot recurse into
the gate. A custom reviewer command is an extension point ([docs/extending.md](docs/extending.md)).

## Host support

Each host is labelled with exactly one of: **enforced, verified live** (a run here produced the
evidence linked); **enforced per documentation, not verified here** (the host documents a blocking
Stop hook, but no live run has been done); **advisory only** (the agent runs the review itself).

| Host | Skill | Stop hook | Status |
|---|---|---|---|
| Claude Code | plugin or `.claude/skills` | plugin `hooks/hooks.json`, or `review-loop install claude` | **Enforced, verified live** through both install paths |
| Codex CLI | `.agents/skills` | `.codex/hooks.json` via `review-loop install codex`, trusted in `/hooks` | **Enforced per documentation, not verified here** |
| Antigravity CLI (`agy`) | `.agents/skills` | `.agents/hooks.json` via `review-loop install antigravity` | **Enforced per documentation, not verified here** |
| Antigravity IDE | `.agents/skills` | `.agents/hooks.json` via `review-loop install antigravity` | **Advisory only**: Stop hooks were reported not to fire in IDE 1.107.0 ([forum report](https://discuss.ai.google.dev/t/stop-and-posttooluse-hooks-in-agents-hooks-json-never-fire-antigravity-ide-1-107-0-windows/178288)); the skill tells the agent to run `review-loop review --host antigravity` itself and paste the result |

Claude Code evidence ([e2e README](docs/evidence/e2e-claude/README.md)): run 3 installed the hook with the `install claude` subcommand; runs 4, 5, 7, 8, 9, 10, 11, 12, 13 and 14 installed the plugin with the two `claude plugin` marketplace commands, so the bundled `hooks/hooks.json` fired, and run 14 was on commit `fd3152a5`, the final code (run 13, on `7560579e`, was the code before the round-4 review fix).

What was run for each host, and what is missing for the others: [docs/hosts.md](docs/hosts.md#what-has-been-run).
Payloads and timeouts are there too.

## Comparison with prior art

| Project | What it is | How review-loop differs |
|---|---|---|
| [hamelsmu/claude-review-loop](https://github.com/hamelsmu/claude-review-loop) | Claude Code plugin; Stop hook makes Claude run a single Codex review pass through its own Bash, then the agent decides what to adopt | Claude-only; review is advisory and one pass, with no verdict and no pass/fail. review-loop decides pass or block from evidenced findings and loops |
| Ralph loop ([technique](https://ghuntley.com/ralph/); Anthropic's [`ralph-loop` plugin](https://github.com/anthropics/claude-plugins-official/tree/main/plugins/ralph-loop), formerly `ralph-wiggum`) | Stop hook re-feeds the same prompt until the agent emits a completion promise | Persistence, not review: the agent grades itself. review-loop's verdict comes from an independent reviewer |
| [agent-courtroom](https://pypi.org/project/agent-courtroom/) (PyPI) | Multi-role "court" (prosecutor, defender, judge) with SHA-256 receipts and an append-only precedent ledger; hook installer for several hosts. Closest match found to a judiciary-with-verdict-ledger package | Heavier, multi-role and package-installed. review-loop is one small skill script, a fixed three-judge panel and a plain ledger, with the reviewer being another host CLI |
| [judicata](https://github.com/philippmelikidis/judicata) | Frozen review contract plus a `.judicata/ledger.jsonl`, Stop gate in warn or block mode | Similar spirit (frozen contract, ledger). review-loop adds mechanical gating, evidence-checked judges, convergence and escalation |
| [Sonar AC/DC](https://www.sonarsource.com/agent-centric-development/) (Agent Centric Development Cycle) | Commercial agent-centric dev cycle verifying output with static analysis and a remediation agent | Static-analysis product and SaaS. review-loop is an LLM reviewer over your own criteria and standards, local and open-source; run your analyzers as `[gate] checks` |

## Status and limits

- Early. Only Claude Code has been run live here; see [host support](#host-support).
- Codex and Antigravity reviewer flags are best-effort and may need tuning as those CLIs change.
- A host can end a turn without a passing review: see [limits that end a turn](#limits-that-end-a-turn).
- An LLM reviewer can miss things and can be wrong. Evidence rules reduce noise; they do not prove
  correctness. Seeded-defect results: [bench/RESULTS.md](bench/RESULTS.md).
- A reviewer can only judge criteria that are checkable; vague criteria give vague reviews.
- `review-loop reset` forgets the task but keeps the ledger and records the reset and the commit HEAD
  was at, so commits made after a reset still count as work that needs a pin.

## Benchmark

`bench/` measures how often a reviewer catches a seeded defect (catch rate) and how often it blocks
correct work (false-block rate), for the same engine used two ways: **plain** (one "review
`git diff HEAD~1`" call, like most review plugins) and **review-loop** (criteria pinned at the
base, then one `review-loop review` round). Results and their limits: [bench/RESULTS.md](bench/RESULTS.md).

Latest full run (run 14, 2026-12-13, commit `fd3152a5`, Sonnet reviewer, 60 model calls, fixtures at that commit):
both conditions blocked 12/12 seeded defects, each for the defect, and 0/6 clean changes, so **review-loop did not beat the plain loop on catch rate** on
this case set. Its gate settled 4 of the 12 defects with no model call, and its reviewer time was
1.8× the plain loop's (216 s vs 119 s).

```sh
python3 bench/run.py --engine claude --max-calls 72 --out bench/runs/run<N>.json   # N: the next number
python3 bench/report.py --all > bench/RESULTS.md   # every bench/runs/run*.json, later runs supersede earlier ones
```

`report.py` appends the hand-written analysis from `bench/ANALYSIS.md` to the generated report, so
regenerating never loses it: edit the analysis there, not in `RESULTS.md`. Given file names instead
(`python3 bench/report.py bench/runs/run14.json`) it prints just their report, without the analysis.

`run.py --help` lists the options (`--engine claude|codex|custom`, `--model`, `--cases`,
`--conditions`, `--timeout`, `--max-calls`, `--call-counter`). It calls the real engine, so it costs
model time: 18 cases in both conditions is 18 plain calls and up to 54 judge calls. Every model call
goes through `bench/callcap.py`, which counts calls under a lock and refuses the one past
`--max-calls`; a refused call is recorded as an error or undecided result, never a verdict.
`bench/e2e_claude.py` is the live Claude Code run behind the host evidence.

The cases' gate checks run `python3 -m pytest -q`, so **pytest must be importable by the `python3` on
PATH** (for example, activate the dev venv from `checks.sh` first). Before any model call, `run.py`
runs each case's checks on its base tree, where they always pass; a case whose checks fail there is
recorded as an environment error, never as a block, and if they fail for every case it stops with
the first failure and spends nothing. A block counts as catching a seeded defect only when its
reason names the defect, by the case's substrings in `bench/evidence.toml`; any other block is
reported as "blocked, wrong reason".

Each `bench/cases/<id>/` holds `case.toml` (the task as a user would phrase it, the defect class and
the expected verdict), `before/` and `after/` trees whose files carry a `.fixture` suffix (so seeded
defects are data, not this project's code), the `criteria.md` a user would have pinned, and
optionally a repo `config.toml`. Every case's tests pass before and after, so each defect is one the
suite does not catch. `run.py` refuses to start while `bench/cases` has uncommitted changes, and
records the fixtures it measured in the results (`fixture_commit` and `fixtures_sha256`).
`tests/test_bench.py` checks the cases and runs the harness with a fake engine.

More: [docs/extending.md](docs/extending.md) (extension points, orchestrators),
[docs/factory-assessment.md](docs/factory-assessment.md) (what the original factory does and what
was ported).

## License

Apache-2.0. See [LICENSE](LICENSE) and [NOTICE](NOTICE).
