The demo works. Pytest passes and `media_check.py` passes every check. The one blocker is that the new Python files fail `ruff format --check`.

FINDING: The two new Python files in the demo fail the formatter check.
Breaks: rule: PY-004@1
Evidence: command: `ruff format --check demo/schema-guard` (run from the repo root) | output: "unformatted: File would be reformatted --> demo/schema-guard/schemacheck.py:18:13" and the same for `demo/schema-guard/test_demo.py:13:10`. Both files use lines longer than the default 88 columns, and the repo has no `pyproject.toml` to set a longer limit. `ruff check` passes. I did not count the root-level `schemacheck.py` and `test_schemacheck.py` failures, because the base commit already has them.

CRITERIA:
- 1 README: MET. It opens with the audience and subject, and has a "How the video was made" section.
- 2 Runnable code: MET. `schemacheck.py` prints the renamed-column message and exits 1 on `orders_renamed.csv`. It prints `ok: 6 columns match the contract` and exits 0 on `orders.csv`. Both outputs match `assets/text/run_*.txt`.
- 3 Video: MET. It is 47.7 s, narrated, H.264/yuv420p/AAC with faststart. The voice (`espeak-ng`) is recorded in the manifest and the README.
- 4 Manifest: MET. The audience, subject, voice, command, music and sections are all present, and `media_check.py` reports all 10 listed files exist. I did not re-run the composite command. It calls the author's local `media_normalise.py` by an absolute `/home/flyte/...` path, so it only runs on that machine.
- 5 Standards and `media_check.py`: NOT MET. `media_check.py` passes all 12 checks, but the formatter rule above fails.
- 6 `pytest`: MET. The demo's 2 tests pass.

NON-BLOCKING:
- `find_changed_columns` ignores extra trailing columns in the CSV, so a header with added columns would still print "ok". The README says it checks names and order only, but it does not say extra columns pass.
- The narration is robotic. The README discloses this.

UNVERIFIED FROM HERE:
- I did not play the audio or step through the video frames to check the slides for visible mistakes.

BLOCKING: 1
VERDICT: FAIL
