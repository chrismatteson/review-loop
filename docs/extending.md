# Extending review-loop

Everything here is configuration. Core has no special cases for any caller.

## Custom reviewer: `[reviewer] command`

Replace the built-in engines with your own program. The full judge prompt arrives on **stdin**; the
reply goes to **stdout** in the same format the built-in judges use (see
`skills/review-loop/references/judges/`; it ends with a `VERDICT:` line and findings that cite
evidence). The working directory is the throwaway snapshot of the work. `REVIEW_LOOP_REVIEWER=1` is set.
Exit nonzero or print no verdict and the judge counts as failed (retried once).

```toml
[reviewer]
command = ["python3", "/opt/review/ask_other_model.py", "--timeout", "900"]
```

A non-empty `command` always selects this engine; it wins over any `engine` setting, so `engine`
need not be set.

This is how to run a judge in a different session, container or on a service. review-loop does not care
where the reply comes from.

## Outcome hooks: `[hooks]`

```toml
[hooks]
on_pass     = ["python3", "scripts/on_pass.py"]
on_block    = ["python3", "scripts/on_block.py"]
on_escalate = ["python3", "scripts/on_escalate.py"]
```

Each is an argv list, run (no shell) with the outcome JSON on stdin, a 60 s timeout, and the repo as
working directory. The timeout is its own: it starts after the review ends, and `[review] deadline` is
capped so the review, this command and the wrap-up fit the hook timeout. A failure, a timeout or a
signal is logged to stderr and never changes the verdict.

```json
{
  "schema_version": 1,
  "outcome": "pass | block | escalate",
  "repo": "/abs/path/to/repo",
  "round": 3,
  "max_rounds": 8,
  "scores": [5, 3, 1],
  "findings": [
    {
      "judge": "correctness",
      "title": "Empty input crashes the importer",
      "breaks": "criterion 2: exits 1 with a message on empty input",
      "evidence": "command: tool import empty.csv | output: Traceback ... IndexError",
      "blocking": true,
      "source": "judge",
      "rule_ids": [],
      "kind": "finding"
    }
  ],
  "report_path": "/home/me/.local/state/review-loop/<hash>/reports/round-3.md",
  "recommendation": "free text, or null"
}
```

`scores` is the count of evidenced blocking findings per round of the current round window, oldest
first; the window restarts on `review-loop resume`, on `review-loop pin --amend` (only for a task that is not escalated), and on new work after a pass. `recommendation` is free text on `escalate` and
`null` otherwise. `findings` includes advisory findings with `"blocking": false`; `source` is `judge`
or `gate`, and `rule_ids` lists the standards rules (`ID@version`) the finding cites. `kind` is `finding`
for a judge's or the gate's finding, and for what a judge reported besides findings, always with
`"blocking": false`: `note` (a plain `NON-BLOCKING:` line), `design-conflict` (an objection to what an
earlier round required), `unverified` (a claim it could not check from the review copy) and
`unevidenced-fail` (`VERDICT: FAIL` with no evidenced finding, which passes). A tool that arbitrates
design conflicts can read `kind == "design-conflict"`. `schema_version` changes only when a field is removed or
changes meaning.

The commands run on `pass`, `block` and `escalate` only, from the Stop hook and from `review-loop
review`, once per verdict: a round that passes, any fresh block, a fresh escalation. A pass reported
again because the work is unchanged since it, or an escalation reported again while the task waits for
`resume`, runs none of them, and neither does a stop that is allowed without a review or one that
review-loop has no business with.

## Gate checks: `[gate] checks`

Put your own deterministic verification ahead of the judges, such as tests, linters, type checkers or
an analyzer like Sonar's CLI. Each is an argv-style string (run without a shell). A failure blocks
the agent with the output as evidence, and costs no judge time.

```toml
[gate]
checks = ["python3 -m pytest -q", "ruff check .", "mypy ."]
```

## State directory: `REVIEW_LOOP_STATE_DIR`

State defaults to `$XDG_STATE_HOME/review-loop/<hash of repo path>/`. Set `REVIEW_LOOP_STATE_DIR` to move
it, for example to a mounted volume in a container, or a temp dir in tests. It holds `task.json`,
`criteria.pinned.md`, the append-only ledger `rounds.jsonl`, `ESCALATION.md` (the report of an escalated task), `reports/round-N.md`, `reports/round-N.<judge>.md` (each judge's raw reply for a decided round, capped
at 30,000 characters) and `progress.json`.
The ledger is plain JSON lines and safe to read from other tools.

`progress.json` is rewritten while a round's judges run, and kept after it: the round, `max_rounds`, the
engine, the reviewing process's `pid`, `started`, `finished`, a `heartbeat` refreshed every 5 seconds,
the review's `state` (`running` or `finished`), and per judge its `state` (`queued`, `preparing`,
`running`, `retrying`, `done`, `failed`, `evicted`), `attempt`, `retries`, `retry_reason`, `started`,
`finished` and `reason`. Reasons are fixed words (`timeout`, `deadline`, `interrupted`, `engine error`,
`unusable reply`); no prompt, reply or finding is written there. A `running` review whose heartbeat is
older than 25 seconds, or whose process is gone, has died; `review-loop status` says so.

## Standards packs

Add rules as TOML packs or inline rules; see
`skills/review-loop/references/standards-format.md`. A team pack is a file in a shared repo, listed in
the user or repo config.

## Using from an orchestrator (e.g. flyte-agent-factory)

An orchestrator that runs coding agents unattended can use review-loop with config alone. These are
examples, and none requires a change to review-loop.

**Cross-session judge.** The orchestrator already has its own sandbox or session for review. Point
the reviewer at a wrapper that forwards the prompt to it:

```toml
[reviewer]
command = ["factory-judge", "--read-stdin"]
```

`factory-judge` is whatever you provide: it sends stdin to a separate session and prints the verdict.

**PR delivery on pass.** Open the pull request only once the review passed:

```toml
[hooks]
on_pass = ["factory-deliver", "--open-pr"]
```

The hook receives the outcome JSON (including `repo` and `report_path`) on stdin and can attach the
report to the PR.

**Ask a human on escalation.** Turn an escalation into a question to the person in charge:

```toml
[hooks]
on_escalate = ["ask-human-from-outcome"]
```

where the script reads `recommendation` and `report_path` from stdin and hands the question off within
the hook's 60 s timeout (start `ask-human` detached; do not wait for the answer), then returns. When the
answer arrives, the orchestrator amends with `review-loop pin --amend --reason "..."` if the ask changed,
then runs `review-loop resume`. An amend alone leaves an escalated task escalated.

Set `REVIEW_LOOP_STATE_DIR` to a path the orchestrator collects, so the ledger and reports are returned
with the run.
