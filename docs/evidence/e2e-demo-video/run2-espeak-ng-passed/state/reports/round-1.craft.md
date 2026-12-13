The demo is mostly sound, but its formatting fails `ruff format --check`, and that is a MUST rule. I counted one blocking finding.

**What I ran**
- `python3 -m pytest -q`: 4 passed.
- `media_check.py` with the manifest passes every check: container, size (47.7 s), resolution, manifest, loudness, true-peak, line-spread, black, freeze, title frame, end frame and audio-silent.
- `ruff check demo` passes.
- `ruff format --check demo` fails on `demo/schema-guard/schemacheck.py` and `demo/schema-guard/test_demo.py`.
- I ran `schemacheck.py` on an empty CSV, a header-only CSV, a reordered header and a 7-column header.

**Blocking**

FINDING: the new demo files fail the formatter check (rule: PY-004@1, ENG-015@1).
Evidence: command: `ruff format --check demo` | output: `2 files would be reformatted` (`schemacheck.py:18` and `:32`, `test_demo.py:13`).
The author wrapped lines at about 100 columns, but no ruff config sets that. Four root-level files already fail the same check in the base commit, but the new files should not add to that. Fix it by running `ruff format demo/schema-guard`, or by adding a `line-length = 100` ruff config that matches what the author wrote.

**Non-blocking**
- **Extra columns pass.** A 7-column header with a trailing `extra` column prints `ok: 7 columns match the contract` and exits 0, so an added column is not caught. The README says it compares "column names and order only", and the criteria ask only for a renamed column, so I did not block on it. The "ok" message could still mislead a viewer, since `find_changed_columns` checks only the contract's columns.
- **Duplicated code.** `demo/schema-guard/schemacheck.py` is byte-identical to the root `schemacheck.py` (ENG-002@1, SHOULD). A demo that must be a self-contained shareable folder (DEMO-009) justifies this, but the two copies can drift.
- **Machine-specific path.** The manifest `command` ends with `python3 /home/flyte/rl/skills/review-loop/scripts/checks/media_normalise.py`. That path only exists on the author's machine, so someone else cannot re-run the command as written. A README note or an env variable would help.
- **Demo-standards items I did not check.** The README's first two lines name the audience and the subject. I did not check that it states the kind of demo (DEMO-001 asks for it), and "showcase demo" appears only at the end of line 2. I also did not step through the video frames for visible mistakes or harness artifacts (MEDIA-005).

**Good**
- `test_demo.py` runs the real command and compares its output with the text shown on screen.
- Every manifest path exists.
- Narration uses the default TTS voice, with the reason recorded.

BLOCKING: 1
VERDICT: FAIL
