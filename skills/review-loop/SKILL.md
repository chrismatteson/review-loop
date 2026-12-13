---
name: review-loop
description: Gates "done" behind an independent, evidence-backed review against pinned acceptance criteria and the user's standards. Use when starting a coding task in a repo that has a `.review-loop/` directory, or when asked to set up, run or troubleshoot a review gate or review-loop itself.
license: Apache-2.0
compatibility: Requires python3.11+, git, and at least one of the claude, codex or agy CLIs (the reviewer runs on an installed engine, preferring one other than the host agent).
---

# review-loop

You are working in a repo where "done" is not your call. When you try to stop, a hook hands your
work to independent reviewers. They check the diff against criteria that were pinned before you
started, and against the user's standards. You stop only when they find nothing blocking, or when
the problem is escalated to the human.

All commands below run from this skill's directory: `python3 <skill>/scripts/review-loop.py <subcommand>`
(`<skill>` is the directory containing this file). Written as `review-loop` below for short.

## 1. Before you start work

1. If the repo has no `.review-loop/` directory, run `review-loop init` to create `.review-loop/config.toml`
   and a `.review-loop/CRITERIA.md` template.
2. Write `.review-loop/CRITERIA.md`: the concrete, checkable criteria for this task, in the user's
   words where you can. Each criterion is something a reviewer could run or read and answer yes or
   no. See `references/criteria-guide.md` for how, with good and bad examples.
   - Good: "`review-loop review --help` exits 0 and lists `--host`."
   - Bad: "The CLI is user friendly."
3. If the ask is unclear, ask the user now. Criteria you invent to fit what you build defeat the gate.
4. Run `review-loop pin` (in a repo with no commit yet it exits 2: commit once first). This records HEAD as the base and freezes a copy of the criteria, the repo
   config, `.review-loop/BRIEF.md` and the repo's standards packs outside the repo. Editing any of them
   afterwards, without `pin --amend`, is itself a blocking finding. `pin` refuses to replace a task
   that has not passed (use `pin --amend`), or one whose work changed since it passed (stop first).

## 2. Do the work

Work normally and commit. Run the project's own tests and checks as you go. The gate runs the checks
listed in `[gate] checks` before any reviewer sees the work, and a failing check bounces you for
free. See `references/config.md`.

## 3. When you stop, the hook reviews

The Stop hook runs the gate (criteria and git filter/attributes configuration unchanged since the pin,
nothing hidden from git, no ignored `conftest.py` or
other file test tooling loads, checks pass, no weakened tests) and then three
independent judges: completeness, correctness, craft. The result is one of:

- **Pass.** You may stop. Report what you did and how the criteria are met.
- **Block.** You get a numbered list of findings, each with evidence (`path:line`, a command and its
  output). Fix **every blocking finding**, then stop again. A new round starts. If claims are listed as
  not verifiable from the review copy, commit the evidence a judge can check (a test, a recorded output).
  - Never weaken, skip or delete a test, and never edit a criterion, to make a finding go away. The
    gate detects it and it counts against you.
  - If a finding is wrong, say so plainly in your next message and show the evidence. Do not
    silently ignore it. A finding that recurs is escalated to the human.
  - Amend criteria only with `review-loop pin --amend --reason "<why>"`, and only when the **user**
    changed the ask. The amendment is shown to the reviewers, who treat scope reductions as suspect.
- **Review could not run** (reviewer crashed, or the review hit `[review] deadline`). The stop is
  blocked. Stop again to retry. Repeated failures escalate.
- **Allowed without a review** (the environment failed, or the stop gave up waiting for another review
  of the same repo). The host shows the reason to the user. Say in your reply that the work was not reviewed, and run
  `review-loop review --host <claude|codex|antigravity>` (your own host, see section 5) yourself if you can.

## 4. Escalation

When the round cap is reached, or the findings stop converging, the hook lets you stop and shows a
report with a recommendation. Tell the user plainly: what is still failing, what you tried, and the
reviewer's recommendation (for example "accept with these caveats", "decide X versus Y", "split the
task"). Then stop. Do not keep working around the gate. Until the user runs `review-loop resume` (never run it
yourself), every stop is allowed and recorded as escalated. If the user changed the ask, amend first with
`review-loop pin --amend --reason "<why>"`: an amend alone does not restart the review of an escalated
task.

## 5. Hosts without a firing Stop hook

On Antigravity IDE the Stop hook has been reported not to fire (IDE 1.107.0). There,
enforcement is advisory and you are the enforcement. Before you declare done, run

```
python3 <skill>/scripts/review-loop.py review --host <claude|codex|antigravity>
```

and paste its full output into your reply. Name the host you are running in: `--host` picks the
reviewer engine, preferring a different one than yours, and it defaults to `claude`, so leaving it out
on Codex or Antigravity can have you reviewed by your own engine. Exit code 0 means pass (or no changes to review), 1 means
block (fix the findings and run it again; with changes but no pinned task it also exits 1: write the
criteria and pin them first), and it also exits 1 when the review could not finish (interrupted, lock
busy, deadline): run it again. 3 means escalated (go to section 4). 2 means a usage or runtime error (a bad invocation, or git, the
engine or state failed): nothing was decided, so fix the cause and run it again. Do the same on any host if the hook is not
installed (`review-loop status` says whether the gate is active and where the hook is installed).

## Other commands

| Command | Use |
|---|---|
| `review-loop status` | Whether the gate is active, where the hook is installed (repo/user), each judge's progress in the running or last review (state, attempt and retries, time taken, why it failed or was evicted; a review whose heartbeat stopped is reported as having died), then round, scores and pinned base |
| `review-loop standards` | The standards the judges will apply to this repo |
| `review-loop reset` | Forget this repo's task state (user's call, not yours). The ledger is kept and records the reset; commits after it still need a pin |
| `review-loop install <host>` | Install the hook for claude, codex or antigravity |
| `review-loop uninstall <host>` | Reverse `install` (user's call, not yours): remove the hook (restoring the config as it was before install), and the skill copy unless another host uses it or it was edited |

## References

- `references/criteria-guide.md`: writing criteria
- `references/config.md`: every config key, with defaults
- `references/standards-format.md`: standards packs, extending and disabling rules
- `references/standards/*.toml`: the default pack and the optional `ux`, `terraform`, `brand-baseline`, `demo`
  and `media` packs; when one is enabled, run the check scripts its rules name (`scripts/checks/`) and report
  any check that could not run, with its reason, rather than passing it
- `references/brand/brand.toml`: the brand template (copy to `.review-loop/brand.toml`); never invent a logo
  or other asset, use the neutral defaults for blank fields and say which fields are missing
