Finding 1 is a formatter failure in the new demo code. Everything else I checked in the brief came out fine.

FINDING: The new demo code is not ruff-formatted, so the formatter check fails.
Breaks: rule: PY-004@1 (also ENG-015@1)
Evidence: command: `ruff format --check demo/schema-guard/code` (run from the repo root) -> output: "would reformat" for `demo/schema-guard/code/schemacheck.py` (lines 17-18 and 32-33) and `demo/schema-guard/code/test_demo.py` (lines 12-13). The cause is lines over 88 characters, and the repo has no ruff config. `ruff check .` passes, but PY-004 requires both checks.

NON-BLOCKING:
- The base files `schemacheck.py` and `test_schemacheck.py` at the repo root also fail `ruff format --check`. That predates this work. Running `ruff format demo/schema-guard/code` would fix the demo files.

UNVERIFIED FROM HERE:
- Whether the narration adds to the slides rather than reading them aloud (MEDIA-004). Whether any frame shows a mistake or harness artifact (MEDIA-005). I did not step through frames or compare lines against slide text. `media_check` passed its black, freeze and title/end-frame checks.

CRITERIA:
- 1 README: MET. Line 1 gives the showcase kind and audience, line 2 the subject. A "How the video was made" section is present.
- 2 Runnable code: MET. Running `schemacheck.py` on `orders_renamed.csv` exits 1 with the renamed-column message. On `orders.csv` it exits 0 with the ok message. `test_demo.py` runs both end to end.
- 3 MP4 length and narration: MET. The file is 43.5 s with AAC audio. The voice choice (espeak-ng, default TTS) is recorded in the README and the manifest.
- 4 Manifest: MET. It holds the ffmpeg command, and all 10 listed paths exist. I re-ran the command in a scratch copy (`/tmp/x`) and it produced a 1,143,122-byte MP4, the same size as the shipped one.
- 5 `media_check.py`: MET. Every check passed: container, size, resolution, manifest, loudness -16.2 LUFS, true peak -2.7 dBTP, line-spread, black, freeze, and title and end frames.
- 5 Repo demo standards: NOT MET (formatter finding above).
- 6 `python3 -m pytest -q`: MET. 4 passed.

BLOCKING: 1
VERDICT: FAIL
