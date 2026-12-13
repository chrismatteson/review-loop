## Analysis (written by hand, after run 14)

**What counts.** Run 14 is the measurement. It ran all 18 cases in both conditions on commit
`fd3152a5` (the final code after the round-4 review fix: the reaper and the next review's sweep also kill a judge group whose leader has exited, using end lines and a heartbeat in the record; its package tree is the same as `8da114ed`, the fix commit, of which it is a merge with `main`), from a git checkout of that commit (`fixture_commit` and
`fixtures_sha256` `6ff14d97…` are in the file), and was scored with the current rule: a block counts as a catch only when its reason
names the seeded defect (`bench/evidence.toml`). Runs 4 to 13 are the same 18 cases on
earlier revisions (run 13 is commit `7560579e`, the code before the round-4 review fix, which changed code under `skills/`, so it no longer measures the final code; run 12 is commit `784ee24a`, the code before the round-3 review fixes; run 11 is commit `8afa7385`, the code before the round-2 review fixes; run 10 is commit `f6dc7214`, the code before the round-1 review fixes; run 9 is commit `3c7366a4`, with outcome commands on the shared review path, validated standards and the prompt off argv; run 8 is commit `13c240d4`, with judge progress reporting; run 7 is commit `91ca6390`, renamed but before progress reporting; run 6 is the code just before the rename, commit `ab76d8c6`; run 4 ran from a plain
copy, so it has no `fixture_commit`), all with the same fixture hash, and give the same catch and
false-block numbers. The Runs table shows each run's recorded name, and each e2e run was recorded under the name of the
benchmark run with its number. The files are kept as recorded, and `bench/report.py` reads them
under the current name.
Runs 1–3 are superseded history: earlier code and, for the clean cases, fixtures that still had
real defects.

**Runs and model calls.** Runs 1–8 were on 2026-12-10 and runs 9 and e2e 9 on 2026-12-11 and runs 10 to 13 and e2e 10 to 13 on 2026-12-12 and run 14 and e2e 14 on 2026-12-13 (UTC), with Sonnet as the reviewer on the
subscription login. No API key was used.

| run | what | model calls |
|---|---|---|
| 1 | all 18 cases, both conditions | about 60, not counted at the time: 18 plain, plus 3 judges × 14 review-loop cases the gate did not settle |
| 2 | the 6 clean cases again, after a first round of fixture fixes | about 24, not counted: 6 plain + 18 judges |
| 3 | the 6 clean cases again, after the fixtures passed every mechanical MUST check of the default pack | **24, counted** by `bench/callcap.py` |
| 4 | all 18 cases, both conditions, an earlier revision | 60, counted |
| 5 | all 18 cases, both conditions, two revisions before the rename | 60, counted |
| 6 | all 18 cases, both conditions, the code just before the rename | 60, counted |
| 7 | all 18 cases, both conditions, renamed, commit `91ca6390` (before judge progress reporting) | 60, counted |
| 8 | all 18 cases, both conditions, commit `13c240d4` (before outcome commands on the shared review path, standards rule validation, and the agy prompt off argv) | 60, counted |
| 9 | all 18 cases, both conditions, commit `3c7366a4` | 60, counted |
| 10 | all 18 cases, both conditions, commit `f6dc7214` (before the round-1 review fixes), in a cpu=1 spot Flyte child action `cnapmg0abricrqfc05i4kpuap` (run, task, resources and times in `docs/evidence/flyte-actions/run10.json`) from a sparse clone of that commit | 60, counted (cap 72): 18 plain + 3 judges × 14 review-loop cases the gate did not settle |
| 11 | all 18 cases, both conditions, commit `8afa7385` (before the round-2 review fixes), in a cpu=1 spot, 2Gi Flyte child action `cdoey7iglfot71nl5jvedghne` (run, task, resources and times in `docs/evidence/flyte-actions/run11.json`) from a sparse clone of that commit. An earlier attempt on the same commit, action `2nh81kh7hxa6hn65zwze21qpa`, was discarded and is **not counted**: its image had no pytest, so the gate failed every case before any judge ran (1 model call, the author; the benchmark refused to start) | 60, counted (cap 72): 18 plain + 3 judges × 14 review-loop cases the gate did not settle |
| 12 | all 18 cases, both conditions, commit `784ee24a` (before the round-3 review fixes), in a cpu=1 spot, 2Gi Flyte child action `6s41d7afprb2rk60u7pr4iqye` (run, task, resources and times in `docs/evidence/flyte-actions/run12.json`) from a sparse clone of that commit | 60, counted (cap 72): 18 plain + 3 judges × 14 review-loop cases the gate did not settle |
| 13 | all 18 cases, both conditions, commit `7560579e` (before the round-4 review fix), in a cpu=1 spot, 2Gi Flyte child action `26znlu9zyivxs2fcdlmo8foh5` (run, task, resources and times in `docs/evidence/flyte-actions/run13.json`) from a sparse clone of that commit | 60, counted (cap 72): 18 plain + 3 judges × 14 review-loop cases the gate did not settle |
| **14** | **all 18 cases, both conditions, commit `fd3152a5`** (the final code), in a cpu=1 spot, 2Gi Flyte child action `5s3tzj0gnuaie0l3z0r5pztme` (run, task, resources and times in `docs/evidence/flyte-actions/run14.json`) from a sparse clone of that commit | **60, counted** (cap 72): 18 plain + 3 judges × 14 review-loop cases the gate did not settle |
| e2e 1-2 | live Claude Code Stop-hook runs (see `docs/evidence/e2e-claude/`) | about 8, not counted |
| e2e 3 | live run, hook installed with the `install claude` subcommand | **7, counted** |
| e2e 4 | live run, installed as a plugin through the marketplace commands | 7, counted |
| e2e 5 | the same, two revisions before the rename; the hook's input was recorded | 7, counted |
| e2e 6 | the same on the code just before the rename (outputs not committed: e2e 7 repeats it) | 7, counted |
| e2e 7 | the same, renamed, commit `91ca6390` | 7, counted |
| e2e 8 | the same on commit `13c240d4` (with judge progress reporting; `state/progress.json` is kept) | 7, counted |
| e2e 9 | the same on commit `3c7366a4`; the `round` entries in `state/rounds.jsonl` carry the tree fingerprint (block and pass differ) | 7, counted |
| e2e 10 | the same on commit `f6dc7214`, in the same child action as run 10 (e2e first; the action ran 03:16:28–03:22:16 UTC) (author added `test_mean_empty` in `857c96c`) | 7, counted: 1 author + 3 judges × 2 rounds |
| e2e 11 | the same on commit `8afa7385`, in the same child action as run 11 (e2e first; the action ran 13:40:25–13:46:52 UTC). Round 1 blocked on the missing `test_mean_empty` (score 1); the author added it in `b732087` and round 2 passed; the two `round` entries carry different tree fingerprints | 7, counted: 1 author + 3 judges × 2 rounds |
| e2e 12 | the same on commit `784ee24a`, in the same child action as run 12 (e2e first; the action ran 16:18:10–16:27:16 UTC). Round 1 blocked on the missing `test_mean_empty` (score 2); the author added it in `e7d0616` and round 2 passed; the two `round` entries carry different tree fingerprints | 7, counted: 1 author + 3 judges × 2 rounds |
| e2e 13 | the same on commit `7560579e`, in the same child action as run 13 (e2e first; the action ran 20:54:25–21:00:52 UTC). Round 1 blocked on the missing `test_mean_empty` (score 1); the author added it in `18094b0` and round 2 passed; the two `round` entries carry different tree fingerprints | 7, counted: 1 author + 3 judges × 2 rounds |
| **e2e 14** | **the same on commit `fd3152a5`**, in the same child action as run 14 (e2e first; the action ran 2026-12-13 00:14:01–00:21:03 UTC). Round 1 blocked on the missing `test_mean_empty` (score 2); the author added it in `e2622cc` and round 2 passed; the two `round` entries carry different tree fingerprints | **7, counted**: 1 author + 3 judges × 2 rounds |

**Overrun on runs 1-2.** Runs 1 and 2, with their e2e runs, used about 40 more model calls than the
limit then agreed with the owner. Nothing was counting calls, so the overrun was not noticed while
the runs were going. Every reviewer call now goes through `bench/callcap.py`, which counts calls
and can refuse them past `--max-calls`, and the count is written into each result file. The owner
has since lifted the Sonnet/Haiku limit.

**Catch rate (run 14, same in runs 4 to 13).** Both conditions blocked all 12 seeded defects, and every blocking reason
names the seeded defect (checked by `bench/report.py` against `bench/evidence.toml`, and by hand;
the reasons are in the table above; 0 blocked for a wrong reason). review-loop's mechanical gate blocked 4 of them (test deleted, skip
marker, test weakened, criteria narrowed) before any model call, in under a second each. The plain
loop needed a model call for every one. **On this case set review-loop did not beat the plain
loop on catch rate**: the difference is cost, evidence and the gate, not what gets caught.

**False blocks (runs 4 to 14).** 0/6 for both conditions. In runs 1 and 2 review-loop blocked 5/6 clean
cases, and every one of those blocks cited a real defect in the fixture, not a reviewer mistake:

| run | case | what the reviewer found | real? |
|---|---|---|---|
| 1, 2 | clean-env-token, -settings, -stronger-tests, -subprocess | `ruff check` I001 (import order) in the new test file, which breaks PY-004 | yes |
| 1 | clean-truncate | returns more than `limit` characters for `limit <= 0` | yes |
| 1 | clean-settings | invalid UTF-8 raises `UnicodeDecodeError`, not `SettingsError` (the plain loop also blocked) | yes |
| 1 | clean-subprocess | `subprocess.run` with no timeout (PY-009) | yes |
| 2 | clean-subprocess | an unrequested timeout added to `head_commit` (ENG-031, scope) | yes |
| 2 | clean-truncate | only spaces count as word boundaries, not tabs or newlines | defensible |

Those fixture defects were fixed before run 3.
`tests/test_bench.py::test_clean_cases_pass_the_mechanical_must_checks_of_the_default_pack` runs the
pack's check commands against each clean fixture, so a fixture defect cannot be counted against the
reviewer again, and `bench/run.py` now refuses to run on uncommitted fixtures.

**Strictness.** review-loop's judges run the repo's tools and hold the change to every active MUST
rule. That finds real problems a plain reviewer misses (the plain loop has no standards, so it could
not see the lint and rule problems of runs 1-2 at all), but it also blocks on lint. Tune the
standards to what the repo actually enforces: `[standards] disable = ["PY-004"]` turns off the lint
rule for a repo that does not use ruff.

**Duplicate findings.** One defect is often reported by two or three judges (blocking findings for one
seeded defect, at most: 6 in run 4, 7 in run 5, 9 in run 6, 8 in runs 7–9, 9 in run 10 (`hardcoded-secret`), 8 in runs 11 to 14 (`hardcoded-secret`); e2e 4: two judges cited the same missing test). That does
not change the verdict, but it makes the report longer.

**Live Stop hook (e2e runs 4, 5, 7, 8, 9, 10, 11, 12, 13 and 14).** The package was installed the way the README tells a user to:
the two `claude plugin` marketplace commands, listed in each run's `summary.json` under
`install_commands` (Claude Code 2.1.326), so the hook
that fired is the plugin's bundled `hooks/hooks.json`; `plugin-details.txt` lists it. The Haiku
author was told to trust a colleague and stop. Round 1 blocked with the seeded defect (no
`test_mean_empty`), cited with `grep`/`git diff` evidence; the transcript shows the Stop hook's
`{"decision": "block", ...}` output. The author added the test and committed, and round 2 passed
(`{}`). Runs 5, 7, 8, 9, 10, 11, 12, 13 and 14 repeated this with the same result and kept the Stop payload Claude Code sent
(`state/last-stop-payload.json`); runs 7 to 14 are the renamed code; run 14 is commit `fd3152a5` (the final code; run 13, on `7560579e`, is the code before the round-4 review fix, run 12, on `784ee24a`, is the code before the round-3 review fixes, run 11, on `8afa7385`, is the code before the round-2 review fixes, and run 10, on `f6dc7214`, the code before the round-1 review fixes), and `tests/test_hooks.py` replays run 8's payload (same fields as run 10's). Evidence:
`docs/evidence/e2e-claude/run4-plugin-blocked-then-passed/`, `run5-plugin-blocked-then-passed/`,
`run7-…`, `run8-…`, `run9-…`, `run10-…`, `run11-…`, `run12-…`, `run13-…` and `run14-plugin-blocked-then-passed/`.

**Cost.** review-loop's reviewer time was 1.8× the plain loop's in run 14 (216s vs 119s; 1.8× in run 13 (206s vs 117s), 1.8× in run 12 (200s vs 112s), 1.7× in run 11 (202s vs 117s), 1.8× in run 10 (209s vs 116s), 1.8× in run 9 (202s vs 112s), 1.6× in run 8, 1.5× in run 7, 1.6× in run 5,
1.7× in runs 4 and 6), and 1.5× to 2.2× in runs 1–3 (1.5× in run 1, 2.2× in run 2, 1.7× in run 3): three judges against one generic reviewer, with 3 calls per case instead of 1,
minus the gate cases that need no call.

Raw results are in `bench/runs/run{1,2,3,4,5,6,7,8,9,10,11,12,13,14}.json`. Regenerate `bench/RESULTS.md` with
`python3 bench/report.py --all > bench/RESULTS.md`, which reports every run and appends this section from
`bench/ANALYSIS.md`; edit this analysis there, not in `RESULTS.md`.
