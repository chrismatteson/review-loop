# review-loop and the factory: what could be replaced

Assessment only; the migration is a follow-up issue (outline in section 6). Factory = `unionai-oss/flyte-agent-factory`
at `f17d93c`, package `src/flyte_agent_factory/`. LOC are `wc -l` at that commit. Claims about the factory
were checked against the source, not only against the research notes.

`review-loop <subcommand>` here is short for `python3 <skill>/scripts/review-loop.py <subcommand>`.

## 1. Summary

- Replaceable: the finding parser and verdict rule, the three judge prompts, the test-weakening gate, round counting
  and the stall rule, and standards loading (factory markdown loads unchanged). That is the mechanical core.
- Stays in the factory: everything that needs Flyte, sandboxes or GitHub (judge scheduling, snapshot upload, PR delivery,
  usage-limit waits, DONE detection), and the extra LLM stages review-loop chose not to have (planner, contract, arbiter, finding re-check).
- Judge prompts differ by design: the factory's judges see a contract, an arbiter ruling set and supervisor "established facts"
  that review-loop does not produce, so replacement is partial until those are either dropped or fed in as extension input.
- No core change or factory-only variant is needed for the integration; one small generic extension (section 5) would help.
- Order: standards (zero risk) -> `_findings.py` -> test-weakening gate -> judges via `[reviewer] command` -> round/escalation logic. Run both side by side before cutting over.

## 2. Replacement table

"Fully / partially / not" is about what review-loop does today, not what it could be taught.
review-loop modules are under `skills/review-loop/scripts/review_loop/`.

| Factory module (LOC) | review-loop module | Replace? | Lost / gained |
|---|---|---|---|
| `_findings.py` (484): FINDING parser, runnable-evidence rule, VERDICT regexes, `decide`, QA/craft finding instructions | `findings.py` + `references/judges/finding-format.md` | **Fully** | Same rule: findings decide, not the `VERDICT:` line. Lost: the finding-check stage (`parse_check`, `build_check_prompt`, `:293-367`) and `_blocking_count`; score is the count of evidenced blocking findings. Gained: `verify_citations` (a `path:line` must exist in the snapshot). |
| `_review.py` (1490): `_JUDGES`, `_qa_prompt`, `_one_judge`, `_evaluate`, `_review_round`, `_stalled`, arbiter | `prompts.py`, `references/judges/*`, `loop.py`, `engines.py` | **Partially** | Judge instructions and prompt sections ported; `_stalled` ported verbatim (`len>=3 and scores[-1] >= scores[-3]`). The arbiter (`:470-514`) stays in the factory; reporting of `DESIGN CONFLICT:`, `UNVERIFIED FROM HERE:` and `NON-BLOCKING:` (`:574-665`, `:724-733`) is ported: they are recorded as advisory findings and shown to the human. Lost: contract section, "established facts", usage-limit handling. Gained: runs on a laptop, each judge in its own throwaway clone of the work (`gitwork.checkout_snapshot`), no Flyte `Dir` upload; recurring-title stall signal. `_one_judge`'s per-judge retry across engines is reduced to one retry. |
| `_reviewer.py` (299): engine routing, `_earlier_requirements`, `Review*` errors | `engines.py`, `prompts.py` (prior-round ledger with the same caps) | **Partially** | Cross-engine routing (Codex vs Claude, spot/seal) not replaced: review-loop picks "a different installed CLI" locally. The ledger helper is ported. |
| `_check_findings.py` (58): re-run each finding's evidence in a fresh copy | none | **Not** | See gap "LLM finding re-check". `verify_citations` covers only citations, not reproduction. |
| `_contract.py` (410): planner (`CONVERGING: YES/NO`), contract C1..Cn, acceptance pin | `state.py` (`criteria.pinned.md`, pin/amend log), `loop.py` (mechanical convergence), `report.py` (recommendation) | **Partially** | Acceptance pinning is replaced (first copy wins; amendments logged and shown to judges). Planner, contract writer and `NEW REQUIREMENT:` extension are not. Convergence is mechanical only, so "circling" is detected by score history and repeated titles, not by an LLM. |
| `_no_verdict.py` (384): classify no-verdict replies, evidence store | `loop.py` (undecided round, retry once, escalate after 3) | **Partially** | The "does not spend a round" rule is kept. No reason taxonomy (`no output`/`turn limit`/...) and no 500-record redacted store. |
| `_verdict_recovery.py` (298): resumed-session verdict follow-up | none (judge is re-run) | **Not, intentionally** | Claude/Codex session-resume specific. Costs a second judge run instead of a 2-turn follow-up. |
| `_pre_review.py` (135): runs demo checks, `checks.sh`, gates; merges into one checklist | `gate.py` | **Fully** for the portable parts | Bounces do not spend a round; cap 5 then escalate, as in the factory. Demo checks are factory-only and stay. |
| `_supervise.py` (1413), round/escalation part `:600-935` | `loop.py`, `report.py`, `hooks.py` | **Partially** | The state machine (rounds, grants up to 2, escalate at cap or when stalled from round 3) is ported. DONE detection via `flyte-note`, the pump, child lanes are not; the Stop hook replaces DONE. Lost: "planner said YES overrides a stall". |
| `_supervise_support.py` (1476): `_done_preflight` `:143`, `_run_declared_checks`, `/review-again`, budget escalation | `gate.py` (criteria, checks, `require_commit`), `cli.py` (`review`, `pin --amend`) | **Partially** | Replaced: ACCEPTANCE present/non-empty, committed tree, `checks.sh`-style commands with timeout. Not replaced: unpushed-commit check, junit/lane/capacity logic. `/review-again` becomes `review-loop review` after escalation, which opens a new window; the cap of 2 grants applies only to automatic grants. |
| `_gates.py` (1492): base capture, attribution, scope, uncommitted, standards rules, waivers wiring | `gate.py`, `gitwork.py` | **Partially** | Base capture (stored in the state dir, outside the repo, which is an improvement over `base-commit` in the workspace) and uncommitted check. Attribution, scope, waiver wiring and `factory:*` rule orchestration are not. |
| `_gate_tests.py` (863): test weakening, fail-to-pass, junit reuse | `gate.py` (weakening only) | **Partially** | Weakening gate (deleted test file, lost `test*` name via `ast`, more skips/xfails) ported, with the `Tests may be removed:` permission line. Fail-to-pass on base and the "no tests for new behaviour" rule are not. |
| `_gate_scope.py` (123) | none | **Not** | Repo-layout specific; see gaps. |
| `_gate_start.py` (548) (+ `_gate_import.py` 176) | none | **Not** | Start-tree reconstruction for debt-vs-regression. review-loop gate-checks are absolute, not relative to the start tree. |
| `_standards.py` (560), `_standards_select.py` (88) | `standards.py` | **Fully** for parse/merge, **partially** for selection | Factory `## ID MUST` markdown loads unchanged; adds TOML packs, `ID@version`, `disable`. Not ported: `detect:` language auto-selection and `Standards:` brief narrowing (review-loop selects by `packs` list). Judge visibility differs: factory shows only judgement-enforced rules to craft; review-loop shows all to craft and MUST rules to the others. |
| `_standards_bundle.py` (342) | none | **Not** | Flyte transport of the standards bundle. |
| `_waivers.py` (133) | none | **Not** | Waivers read from the owner's remote; see gaps. |
| `_judge_inputs.py` (507): canonical diff hash, `recreate_diff`, audit entry | none (`gitwork.py` fingerprint only) | **Not** | review-loop fingerprints the tree for "already passed"; it does not record a reproducible diff hash per judge. Candidate to upstream (needs only the `_seal_git` import dropped). |
| `_module_size.py` (101): 1500-line, no-growth check | none (could be a `[gate] checks` command) | **Not** | Trivially expressed as a configured check; not shipped. |
| `_review_wait.py` (152), `_review_advice.py` (121) | none | **Not** | Usage-limit waits and Flyte-flavoured escalation text. |
| `_judgement.py` (531) | none | **Not** | Triage of `ask-human` questions, not the review. Only its waiver-phrase guard is reusable. |

## 3. Gaps: factory capabilities review-loop deliberately lacks

| Capability (factory source) | Decision | Reasoning |
|---|---|---|
| Contract writer + `C1..Cn` assertions (`_contract.py:224-266`) | **Keep in factory, on top** | Needs an extra LLM call and a place to freeze it. The factory can freeze a contract and hand it to review-loop as the pinned criteria file (`CRITERIA.md`), so judges grade against it with no review-loop change. |
| Arbiter of design conflicts (`_review.py:470-514`) | **Keep in factory**; upstream later only if laptop use shows conflicts | Another LLM stage at xhigh effort. review-loop reports each conflict to the human and escalates with a "decide <conflict>" recommendation when a finding recurs; a factory arbiter can read `kind == "design-conflict"` from the extension payload. |
| Planner LLM convergence call (`_contract.py:96-161`) | **Keep in factory**; maybe upstream an optional hook | review-loop's mechanical rule is the factory's fallback rule (`converging is None and _stalled`). The difference: the factory lets `CONVERGING: YES` override a stall. Measure how often that matters before upstreaming (section 6). |
| LLM finding re-check (`_check_findings.py`) | **Upstream later** (optional, off by default) | The most likely quality gain. It filters findings whose evidence does not reproduce. Needs a second fresh snapshot and a cheap model; skipped now to keep the laptop cost to three calls per round. |
| Fail-to-pass proof on base (`_gate_tests.py:677-863`) | **Upstream later** | Portable via a throwaway clone at the base commit, as the judges' snapshots are made. Not in the first version because it needs a runner for arbitrary test commands. Until then the factory keeps it as a `[gate] checks` command. |
| Attribution and scope gates (`_gates.py`, `_gate_scope.py`) | **Keep in factory** | Monorepo identity email and `projects/<folder>` layout; no meaning for a single laptop repo. The factory can express "owner-protected paths" as a configured check command. |
| Start-tree debt suppression (`_gate_start.py`) | **Drop** for review-loop; **keep** in factory | Needs reconstructing the start tree, tied to the factory's workspace layout. Without it review-loop's checks are absolute, so a repo with existing lint debt must scope its commands. |
| Sealed sandbox judges on a snapshot upload (`_evaluate`, `:1139+`) | **Keep in factory**, via `[reviewer] command` | The judge process runs in a sealed child action; review-loop only needs a command that takes the prompt on stdin and prints a reply. |
| Carried verdicts keyed by sha (`_keep_carried`, `_take_carried`) | **Drop** | review-loop re-runs all judges on a changed tree and skips the whole review when the tree fingerprint equals the last passed one. Partial carry saves spend only when one judge was undecided; revisit if undecided rounds turn out common. |
| Waivers from the owner's remote (`_waivers.py`) | **Keep in factory** | review-loop has no owner/author split on a laptop. The equivalent for a laptop is `[standards] disable` in the user config (outside the repo). A factory waiver can be applied by the factory writing the repo config before the session starts. |
| Usage-limit waits (`_review_wait.py`) | **Keep in factory** | review-loop treats an unusable judge as an undecided round (no round spent, escalate after 3). The factory's wait-and-resume needs its scheduler. |

## 4. What the factory would still need on top

- **Flyte scheduling of judges as child actions.** A `[reviewer] command` that submits the judge as a child action (the
  design guidance says anything submitted from a session becomes one) and waits. Not in review-loop.
- **Sealed sandboxes.** Snapshot upload, no network except the model, no Flyte client. review-loop only provides a throwaway
  clone of the work as cwd (no remote, its own object store), which the custom command can tar and ship.
- **PR delivery.** `[hooks] on_pass` can start it; it receives the outcome JSON, not the commit list.
- **ask-human and escalation conditions.** `[hooks] on_escalate` can open the question. The hook has a 60 s timeout
  (`config.EXTENSION_TIMEOUT`), so it must start `ask-human` detached, not wait for the answer.
- **Review-again grants.** Humans run `review-loop resume` (after `pin --amend` if the ask changed; an amend alone does not resume); the factory's `/review-again` button maps to running
  that command in the engine session.
- **Multi-project layout and scope.** review-loop sees one repo root; the factory runs `.review-loop/` per project directory and
  keeps its attribution/scope checks outside review-loop.
- **Budget and usage routing.** Model/effort per role (`_policy.py`) and spend caps are the factory's. Per-judge model is one
  global `[reviewer] model` here.
- **The supervisor's DONE detection.** The factory's DONE is an explicit `flyte-note` the supervisor reads; review-loop's trigger is the
  Stop hook. If the factory keeps its supervisor, the engine session's Stop hook would run first and the factory's DONE would arrive later.
  Resolve that in the follow-up (see risks).

## 5. Integration sketch (documented extension points only)

The factory installs review-loop into an engine session as any user would: `review-loop install claude` (or `codex`) in the
workspace, then writes `.review-loop/config.toml`. Other points used:

- `[reviewer] engine = "custom"`, `command` = argv; prompt on stdin, reply on stdout, cwd = the throwaway snapshot.
  Every reviewer process gets `REVIEW_LOOP_REVIEWER=1`, so the hook does not recurse.
- `[hooks] on_pass` / `on_escalate`: argv lists, outcome JSON on stdin, 60 s limit.
- `[standards] packs = [...]`: the factory's markdown standards files, loaded unchanged. A pack is a built-in name, a file (`.toml` or `.md`) or a directory (its `*.toml` and `*.md` files,
  not recursive), so `packs = ["<workspace>/standards"]` loads the top-level standards and the factory
  lists language packs (`standards/languages/python.md`, ...) as further entries for the ones its selector chose.
- `REVIEW_LOOP_STATE_DIR`: put the state dir where the factory can read it (rounds ledger, `ESCALATION.md`, reports) and the
  session cannot write. Set it in the hook's environment, not inside the repo.

```toml
# <workspace>/.review-loop/config.toml, written by the factory before the session starts
[review]
judges = ["completeness", "correctness", "craft"]
max_rounds = 8
craft_blocking = "must-rule"      # factory default: craft advisory

[gate]
require_commit = true
check_timeout = 900
checks = ["bash checks.sh", "python3 -m factory_gates.module_size --max 1500"]

[reviewer]
engine = "custom"
# One judge per call; the wrapper uploads $PWD, runs the judge as a sealed child action, prints its reply.
command = ["factory-judge", "--sealed", "--role", "verify"]
timeout = 1800

[standards]
packs = ["/workspace/.claude-flyte/standards/engineering.md", "/workspace/.claude-flyte/standards/security.md"]
extend = false                    # the factory's selected set replaces the built-in default

[hooks]
on_pass = ["factory-hook", "deliver-pr"]
on_escalate = ["factory-hook", "ask-human", "--detach"]
```

`factory-judge`, `factory-hook` and `factory_gates.module_size` are factory code (the sandbox wrapper, a PR/ask-human launcher, and `_module_size.py`
as a command). They live in the factory, not in review-loop. Judges are one call per judge, so the wrapper must work out which
judge it is from the prompt (it opens with "You are the **{judge}** reviewer").

No core change or factory-only variant is needed for any of the above. Proposed small generic features, each useful outside the factory:

1. **Extra facts for judges**: `[review] facts_command = [...]`; stdout is added to the judge prompt as "Established facts (not from the author)".
   Replaces the factory's push-state and child-action facts; without it, only the gate results reach the judges.
2. **Judge name in the environment** (`REVIEW_LOOP_JUDGE=correctness`) for custom reviewer commands, so the wrapper does not parse the prompt.
3. **Hook outcome carries the commit range** (base and head sha) so `on_pass` can build a PR without asking git.
4. **Per-judge model** (`[reviewer.models]`), to mirror the factory's policy of a stronger arbiter and cheaper checker later.
5. **Optional finding re-check stage**, if upstreamed (section 3).

## 6. Risks and migration plan

**Risks**
- *Prompt drift.* The ported prompts drop the contract, arbiter rulings and Flyte facts. Judge strictness may change, in either direction.
- *Two trigger points.* The factory's supervisor DONE and review-loop's Stop hook could each run a review and double the spend, or disagree.
- *Sandbox and hook timeouts.* A sealed child action that queues for a long time still must finish within the host's hook timeout (3600 s in the shipped
  config); a queued judge that times out is "undecided" and, after 3 rounds, escalates.
- *Fail-open.* review-loop allows the stop on an internal error and records "unreviewed". The factory's gate fails closed on a missing review. The sessions must check the
  state dir for "unreviewed" before treating DONE as reviewed.
- *Lost checks.* Attribution, scope, fail-to-pass, waivers and start-tree suppression have no equivalent until kept as configured checks.
- *Weakening of the gate from inside.* The session can write `.review-loop/config.toml` and the user config. Both are pinned with the task, so an edit after the pin blocks until `review-loop pin --amend`, and a pass after an amend tells the human what changed; an edit before the pin is not caught. The factory must therefore pin, or write both configs, from outside the session.

**Replay corpus.** `docs/judgement-replays.md` covers only the `ask-human` judge (6 fixtures in `tests/fixtures/judgement/`), not the review, so it
cannot be used for this. What exists for the review: the 45-decision judge self-agreement study replayed by `factory-improvement/judge_consistency/`
(`run.py`, `analyze_after.py`) with stored prompts and workspaces. Its raw data is private and not in the public checkout; availability needs confirming with the owners. The seeded
`tests/fixtures/bench/*_start`/`*_ref` projects are a second, public source (start and reference trees).

**Follow-up issue outline**
1. Confirm what review data is available (the study's 45 decisions and their reviewed commits); decide how many seeded-defect trees from `bench/` are usable.
2. Standards: point the factory's `.claude-flyte/standards/` at review-loop; check `review-loop standards --json` against the factory's selected set for every shipped pack. Measure: identical rule IDs and levels.
3. `_findings.py`: run both parsers on every stored judge reply. Measure: identical verdict and identical blocking-finding set. Accept 100%.
4. Test-weakening gate: run both on the bench projects and on the factory's recent deliveries. Measure: agreement, false positives.
5. Judges, shadow mode: run review-loop's judges via the custom command next to the factory's own judges on the same commits. Measure: verdict agreement per judge, finding overlap, reproduced-evidence rate, cost and wall-clock per round, undecided rate. Compare with the factory's own self-agreement numbers from the judge-consistency study as the noise floor.
6. Round logic: replay stored round-score sequences through review-loop's rule and the factory's rule (with and without the planner call). Measure: rounds to pass, number and timing of escalations, and cases where the planner's YES overrode a stall.
7. Decide per gap in section 3 (finding re-check, fail-to-pass first) and file the generic features of section 5.
8. Cut over per engine session behind a flag: review-loop in the engine session, supervisor consumes `on_pass` / `on_escalate` instead of running `_evaluate`. Keep the old path for one release.
