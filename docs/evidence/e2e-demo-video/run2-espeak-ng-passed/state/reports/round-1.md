review-loop review, round 1 of 4: 2 blocking finding(s).

1. [correctness] The two new Python files in the demo fail the formatter check. [PY-004@1]
   Breaks: rule: PY-004@1
   Evidence: command: `ruff format --check demo/schema-guard` (run from the repo root) | output: "unformatted: File would be reformatted --> demo/schema-guard/schemacheck.py:18:13" and the same for `demo/schema-guard/test_demo.py:13:10`. Both files use lines longer than the default 88 columns, and the repo has no `pyproject.toml` to set a longer limit. `ruff check` passes. I did not count the root-level `schemacheck.py` and `test_schemacheck.py` failures, because the base commit already has them.

2. [craft] the new demo files fail the formatter check (rule: PY-004@1, ENG-015@1). [ENG-015@1, PY-004@1]
   Breaks: -
   Evidence: command: `ruff format --check demo` | output: `2 files would be reformatted` (`schemacheck.py:18` and `:32`, `test_demo.py:13`).
   The author wrapped lines at about 100 columns, but no ruff config sets that. Four root-level files already fail the same check in the base commit, but the new files should not add to that. Fix it by running `ruff format demo/schema-guard`, or by adding a `line-length = 100` ruff config that matches what the author wrote.

Not verifiable from the review copy (commit evidence a judge can check):
- [correctness] I did not play the audio or step through the video frames to check the slides for visible mistakes.

Non-blocking (no need to act):
- [completeness] The manifest `command` ends by calling `media_normalise.py` at `/home/flyte/rl/skills/review-loop/scripts/checks/`, an absolute path on the author's machine. The rerun worked here because the script exists at that path. Someone without it must edit the command.
- [completeness] A `__pycache__` directory sits in the demo folder. It is a local artifact, probably untracked.
- [correctness] `find_changed_columns` ignores extra trailing columns in the CSV, so a header with added columns would still print "ok". The README says it checks names and order only, but it does not say extra columns pass.
- [correctness] The narration is robotic. The README discloses this.
- [craft] Extra columns pass.** A 7-column header with a trailing `extra` column prints `ok: 7 columns match the contract` and exits 0, so an added column is not caught. The README says it compares "column names and order only", and the criteria ask only for a renamed column, so I did not block on it. The "ok" message could still mislead a viewer, since `find_changed_columns` checks only the contract's columns.
- [craft] Duplicated code.** `demo/schema-guard/schemacheck.py` is byte-identical to the root `schemacheck.py` (ENG-002@1, SHOULD). A demo that must be a self-contained shareable folder (DEMO-009) justifies this, but the two copies can drift.
- [craft] Machine-specific path.** The manifest `command` ends with `python3 /home/flyte/rl/skills/review-loop/scripts/checks/media_normalise.py`. That path only exists on the author's machine, so someone else cannot re-run the command as written. A README note or an env variable would help.
- [craft] Demo-standards items I did not check.** The README's first two lines name the audience and the subject. I did not check that it states the kind of demo (DEMO-001 asks for it), and "showcase demo" appears only at the end of line 2. I also did not step through the video frames for visible mistakes or harness artifacts (MEDIA-005).

The judges' full replies: /tmp/review-loop-e2e-demo-40h18jkx/state/reports/round-1.completeness.md, /tmp/review-loop-e2e-demo-40h18jkx/state/reports/round-1.correctness.md, /tmp/review-loop-e2e-demo-40h18jkx/state/reports/round-1.craft.md

Fix these, then stop again.

Written 2026-12-13T15:27:48Z.
