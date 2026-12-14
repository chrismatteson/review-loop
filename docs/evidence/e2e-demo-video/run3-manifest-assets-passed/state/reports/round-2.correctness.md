The round 1 finding is fixed, and I found nothing blocking.

**Round 1 finding (`ruff format --check` failing on the demo code):** fixed. `ruff format --check demo` now reports "3 files already formatted", and `ruff check .` passes.

**What I ran:**
- `python3 -m pytest -q` from the repo root: 4 passed. `python3 -m pytest -q code` from the demo folder: 2 passed.
- `media_check.py schema-guard.mp4 --manifest assets/manifest.json` passes every check:
  - MP4 container is H.264, yuv420p, AAC, faststart.
  - It runs 43.5 s at 1920x1080.
  - The manifest lists 10 files and all are present.
  - Loudness is -16.2 LUFS and true peak is -2.7 dBTP.
  - The 5 narration lines differ by 0.2 LU.
  - Black, freeze, title-frame and end-frame checks pass.
  - The audio is audible.
- The demo itself, as the README describes it:
  - `orders_renamed.csv` prints `schema changed: column 'customer_id' is not where the contract expects it` and exits 1.
  - `orders.csv` prints `ok: 6 columns match the contract` and exits 0.
  - Both match the README.
- One edge case: an empty CSV gives an empty header, so every contract column counts as changed and it fails loudly. That is acceptable.

**CRITERIA:**
- README starts with audience and subject, and says how the video was made: MET (read it).
- Runnable code in `demo/schema-guard/`: MET (ran both cases and the tests).
- MP4 is 30 to 60 s with narration, and the voice choice is recorded: MET (43.5 s, audible audio, espeak-ng noted in the README).
- Manifest records the sources and the ffmpeg command: MET (the `manifest` check passes). I did not re-run the composite command.
- Meets the demo and media standards: MET for what I could run. The `media_check.py` run passes.
- `python3 -m pytest -q` still passes: MET.

NON-BLOCKING:
- `find_changed_columns` and `main` have docstrings over 88 characters. `ruff format` does not wrap docstrings and `ruff check` passes, so this does not break anything.

BLOCKING: 0
VERDICT: PASS
