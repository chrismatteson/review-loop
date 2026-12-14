I found nothing blocking in this round. The round 1 formatting finding is fixed.

**Round 1 finding:** `ruff format --check demo` now reports "3 files already formatted", and `ruff check demo` passes.

**CRITERIA:**
- README opens with the audience and subject, and says how the video was made: MET. I read the file. Line 1 names the audience and line 2 names the subject. It has a "How the video was made" section.
- Runnable code that the video shows, and it runs: MET. I ran both README commands. The renamed file printed the "schema changed" message and exited 1. The good file printed "ok: 6 columns match the contract" and exited 0. `pytest -q code` gives 2 passed.
- MP4 of 30 to 60 seconds with narration, and the voice choice recorded: MET. `media_check.py` reports 43.5 s, H.264/yuv420p/AAC with faststart, and audible audio. The README records the voice as `espeak-ng` en-us, default text-to-speech, with the reason.
- `assets/manifest.json` records the sources and the ffmpeg command: MET. The manifest check passes with 10 files listed and all present. I did not re-run the command in a scratch copy, so that part is UNVERIFIED.
- `media_check.py` passes: MET. All 12 checks pass, including loudness at -16.2 LUFS, true peak at -2.7 dBTP and line spread of 0.2 LU.
- `python3 -m pytest -q` still passes: MET. The root run gives 4 passed.

**NON-BLOCKING:**
- The `espeak-ng` voice is robotic. The README says so, and it is the only engine on this machine.

**UNVERIFIED FROM HERE:**
- Re-running the manifest's ffmpeg `command` to re-render the video. I did not run it.
- Frame-by-frame legibility of the slides. I did not extract and read the frames.

BLOCKING: 0
VERDICT: PASS
