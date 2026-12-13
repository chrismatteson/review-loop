The round 1 formatting finding is fixed, and I found nothing else that blocks.

**Round 1 finding (PY-004@1, ruff format):** fixed. `ruff format --check demo/schema-guard` now reports "3 files already formatted", and `ruff check demo/schema-guard` passes.

**Criteria:**
- **README opens with audience and subject and says how the video was made:** MET. I read it.
- **Runnable code that the video shows:** MET. I ran `schemacheck.py` on both data files:
  - The renamed-column file prints `schema changed: column 'customer_id' is not where the contract expects it` and exits 1.
  - The good file prints `ok: 6 columns match the contract` and exits 0.
  - Both outputs match what the README says.
- **MP4 is 30 to 60 seconds and narrated:** MET. `ffprobe` shows h264, yuv420p and aac audio, 47.68 s. The README names `espeak-ng` as the voice and gives the reason.
- **Manifest records the sources and the ffmpeg command:** MET. `media_check.py` says all 10 listed files are present. I did not re-run the manifest `command`.
- **Demo and media standards, and the `media_check.py` run passes:** MET. Every check passes: container, size, resolution, manifest, loudness (-16.2 LUFS), true peak (-2.6 dBTP), line spread, black, freeze, title frame, end frame and audio audible. I did not step through the frames by eye.
- **`python3 -m pytest -q` still passes:** MET. The root run gave 4 passed and the run from the demo folder gave 2 passed.

BLOCKING: 0
VERDICT: PASS
