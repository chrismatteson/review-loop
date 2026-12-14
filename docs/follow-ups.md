# Follow-ups

Work that is known and deliberately left for later.

## Parallelise the test suite (pytest-xdist)

`checks.sh` is dominated by pytest: 1323 tests (1302 when the timings below were measured), most of which start real `git` and review-loop
processes. Measured on 2026-12-12 unless stated, 4 vCPUs, warm venv:

| run | node load average | `checks.sh` end to end | pytest alone |
|---|---|---|---|
| 956 tests, a run that then stopped on a lint error | ~11 | 15m16s or more | 15m16s |
| 894 tests, two runs | ~24 | 13m52s, 10m17s | 13m44s, 10m12s |
| 957 tests from a plain copy, two runs | 9.1 falling to 7.3 | 8m16s, 6m54s | 8m01s, 6m51s |
| 965 tests from a plain copy as a non-root user (uid 1000), two runs | 11.7 falling to 6.8 | 7m51s, 8m30s | 7m36s, 8m23s |
| 984 tests from a plain copy as a non-root user (uid 1000), two runs | 18.6, 13.4, then 16.4 | 13m52s, 9m27s | 13m17s, 9m19s |
| 985 tests from a plain copy as a non-root user (uid 1000), two runs | 13.6, 12.9, then 11.4 | 14m17s, 11m34s | 13m58s, 11m28s |
| 1003 tests from a plain copy as a non-root user (uid 1000), two runs | 12.8, 15.4, then 13.2 | 14m52s, 9m37s | 14m28s, 9m30s |
| 1004 tests, an earlier commit, from a plain copy as a non-root user (uid 1000), two runs on 2026-12-13 | 10.2, 6.8, then 16.0 | 8m39s, 9m18s | 8m25s, 9m13s |
| 1244 tests at commit c1967bb9, in place, as a non-root user (uid 1000), one run on 2026-12-13 | about 3 | 6m55s | 6m52s |
| the same 1244 tests on a separate 4-vCPU node with a static ffmpeg build, one run | not recorded | 42m05s | 41m43s |
| 1290 tests (round 5, with espeak-ng installed), in place, as a non-root user (uid 1000), in a 4-vCPU Flyte sub-agent container with a relocated Debian ffmpeg 5.1, one run on 2026-12-13 | about 12 | 15m25s | 15m16s |
| 1302 tests (round 6), in place, as a non-root user (uid 1000), in a 4-vCPU Flyte sub-agent container with a static ffmpeg 8.0 build, one run on 2026-12-13 | not recorded | 12m46s | 12m40s |

The CI job's `timeout-minutes` (31) is set to about twice the worst of these runs on this project's usual node (15m16s); the 42m05s run on a separate node with a static ffmpeg build would exceed it. Running the tests with
`pytest-xdist` (`-n auto`) should cut the wall time roughly by the core count. Before turning it on:

- add `pytest-xdist` to `requirements-dev.in` and re-lock `requirements-dev.txt` with hashes;
- check tests that look at machine-wide state rather than their own temp dirs: the reaper tests
  (`tests/test_loop.py`, `tests/test_engines.py`) find reapers with `pgrep` and match them on their own
  snapshots dir or record path, which is safe across workers, but any new `pgrep`/`ps` assertion must do
  the same;
- tests that set process-wide state (`procs._groups`, `procs._record`, environment variables through
  `monkeypatch`) are per process and so stay safe under xdist's process workers;
- then lower `timeout-minutes` in `.github/workflows/checks.yml` to about twice the new worst case.

## Several audio tracks (two languages, commentary)

A video with more than one audio stream is out of scope. MEDIA-001 says a deliverable has at most one audio
stream, `media_check.py` fails `container` on a second one and prints `not run:` for the three audio checks,
and `media_normalise.py` refuses the file. Browsers, chat tools and slide decks play the first track with no
way to choose, so a second language cannot be delivered in one MP4 this way, and each track would need its own
loudness, true-peak and silence check, with its own fix.

It waits because supporting a second track is a product decision: which track the bars describe, whether each
language is its own file, and how the manifest names them. Today a second language is its own MP4.

## Give the reaper a place to report

The reaper (`procs.reap_when_closed`) runs with its stderr discarded. When it cannot check a recorded
process (for example `ps` is missing), it leaves no trace of its own: the record stays in place, and the
next review's `_sweep_stale_scratch` repeats the check and prints what it could not check.

It waits because a durable place that `status` reads is a design decision, not a cleanup: where the report
lives, how long it is kept, and who reads it.

## Run the process tests on macOS

The reaper and `kill_recorded` tests (`tests/test_engines.py`, `tests/test_loop.py`) have only run on Linux.
`kill_recorded` reads every process's group and age with one `ps -A -o pid=,pgid=,etime=`; that the macOS `ps` prints the same
`[[dd-]hh:]mm:ss` form is assumed from POSIX, not observed. Run the suite on a Mac before relying on it there.

## A judge's finding written as `command: … -> output` is demoted

A judge that writes a finding's evidence as `command: … -> output` instead of `| output:` has the finding
demoted (seen in e2e run 13:
`docs/evidence/e2e-claude/run13-plugin-blocked-then-passed/state/reports/round-1.{completeness,correctness}.md`).

It waits because the finding-format file tells judges to write `| output:`, so the judge broke the format it
was given, and loosening the parser (`findings.py`) to accept the other form is a product decision about what
counts as evidence, not a cleanup.

## Naming (#224) and UI storybook (#225) standards

Issue #228 asked for the naming (#224) and UI storybook (#225) standards to be folded into the optional packs if
they had landed. On 2026-12-13 neither had: the workspace `standards/` and flyte-agent-factory main have no
naming or storybook rules. When they land, port each into its own optional pack (`naming.toml`, `storybook.toml`),
or into `ux.toml` if the rules are UX rules, using the same header convention (`# Derived from`, `# Reworded:`).
`tests/test_packs_optional.py` covers any new pack file automatically.

