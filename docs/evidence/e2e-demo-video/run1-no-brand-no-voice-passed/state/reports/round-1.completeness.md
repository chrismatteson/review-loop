Every clause I could reach has evidence behind it. I found nothing blocking.

CRITERIA:
- README starts with audience and subject, and says how the video was made: MET. I read the README: lines 1–2 give audience then subject, and it has a "How the video was made" section.
- Runnable code in `demo/schema-guard/` that runs: MET. `code/schemacheck.py` prints `ok: 6 columns match the contract` and exits 0 on `orders.csv`. On `orders_renamed.csv` it prints the `customer_id` message and exits 1.
- MP4 of 30–60 s with narration, best default voice recorded: MET. The MP4 is 40.08 s, h264/yuv420p/aac. The manifest `voice` object and the README both record flite `slt` and why. I did not check which TTS tools this machine has, so "best available" rests on the README's account.
- Manifest records sources and the ffmpeg command: MET. I re-ran the manifest `command` in `demo/schema-guard` with the output redirected to `/tmp/out.mp4`. It exited 0 and produced a 40.08 s video.
- `media_check.py` passes: MET. I ran it with `--manifest`, no `--brand`, because no brand file exists. All 11 checks passed, including loudness at -16.0 LUFS, true peak at -1.5 dBTP, and a line spread of 1.3 LU.
- `python3 -m pytest -q` passes: MET. 4 passed.

The demo satisfies the DEMO and MEDIA rules I walked through. The README names the kind and the audience/subject, and the manifest matches. The folder holds only the README, code, MP4, assets and a test. The on-screen text on slide 04 matches the real run output.

NON-BLOCKING:
- `code/schemacheck.py` is a reformatted copy of the repo-root `schemacheck.py`: the line wrapping differs, the behaviour is the same. This is not drift now but could become it later.
- The title and end-frame checks only verify the background colour. I read one slide (04) and it is legible, but I did not read all five.

BLOCKING: 0
VERDICT: PASS
