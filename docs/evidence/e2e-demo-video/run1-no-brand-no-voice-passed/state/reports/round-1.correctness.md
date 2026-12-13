The demo package works. I found nothing blocking.

**What I ran**
- `python3 -m pytest -q` passes (4 tests).
- `ruff check` passes. `ruff format --check` fails only on the root-level `schemacheck.py` and `test_schemacheck.py`, which are outside this work.
- `ruff check --select D demo` passes.
- Both commands the video shows give the claimed results from `demo/schema-guard/code`:
  - `orders.csv` prints `ok: 6 columns match the contract` and exits 0.
  - `orders_renamed.csv` prints `schema changed: column 'customer_id' is not where the contract expects it` and exits 1.
- `media_check.py` with the manifest passes every check (container, size, resolution, loudness, true-peak, line-spread, black, freeze, title-frame, end-frame, audio-silent). The result is the same with the neutral brand file.
- I re-ran the manifest `command` in a scratch copy of `assets/`. It exited 0 and produced a 40.08 s MP4 of the same size as the shipped one.
- I read slides 01, 02 and 04. The text is legible, the on-screen output matches the real run, and no harness UI or agent names appear.

**CRITERIA**
- README begins with audience and subject and explains how the video was made: MET (read the README).
- `code/` holds runnable code that the video shows: MET (ran both commands; `test_demo.py` passes).
- MP4 is 30–60 s with narration, voice choice recorded: MET (40.1 s; the manifest `voice` object and README agree on flite slt).
- Manifest records sources and the ffmpeg command: MET (re-rendered from the recorded command).
- Demo and media standards and a passing `media_check.py` run: MET for what I checked.
- Full pytest still passes: MET.

**NON-BLOCKING**
- `schemacheck.py` accepts extra trailing columns ("ok: 7 columns match"). The README states that it checks names and order only, so this is defensible.
- Narration on slide 02 partly repeats the slide text.

BLOCKING: 0
VERDICT: PASS
