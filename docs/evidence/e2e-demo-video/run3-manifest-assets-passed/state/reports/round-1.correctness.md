The demo works. I found one blocking issue, in formatting.

**What I ran**
- `media_check.py` on the video with its manifest passed every check: container, size (43.5 s), resolution, manifest, loudness (-16.2 LUFS), true peak, line spread, black, freeze, title frame, end frame and audio.
- The README command prints the failure message and exits 1 on `orders_renamed.csv`. On `orders.csv` it prints "ok: 6 columns match the contract" and exits 0. The data matches what the slides claim.
- I re-ran the manifest's ffmpeg command in a scratch copy of the folder. It produced `schema-guard.mp4` at 1,143,122 bytes, the same size as the committed file.
- `python3 -m pytest -q` passes (4 tests), and `ruff check .` passes.
- The demo's code and test files are new, and no tests were weakened or removed.

**Criteria**
- README begins with audience and subject and says how the video was made: MET (read it).
- Runnable code is in `code/` and runs: MET (ran the command, and the end-to-end test passes).
- MP4 is 30 to 60 seconds with narration, and the voice choice is recorded: MET (43.5 s, `voice` block in the manifest and README).
- Manifest records the sources and the ffmpeg command: MET (command re-ran and rendered a video).
- Meets the demo and media standards and the `media_check.py` run passes: NOT MET (see the finding below).
- `python3 -m pytest -q` still passes: MET.

FINDING: The two new Python files in `demo/schema-guard/code/` fail `ruff format --check`.
Breaks: rule: PY-004@1
Evidence: command: `cd <repo root> && ruff format --check demo` → output: "2 files would be reformatted, 1 file already formatted", naming `demo/schema-guard/code/schemacheck.py` and `demo/schema-guard/code/test_demo.py`. The repo has no ruff config, so the default 88-column limit applies. The author's lines run past 88 columns, for example `code/schemacheck.py:18` and `code/test_demo.py:12`. Fix by running `ruff format` on the files, or by committing a ruff config that sets `line-length = 100`.

NON-BLOCKING:
- The repo's root `schemacheck.py` and `test_schemacheck.py` fail `ruff format --check` the same way. They predate this work, so that is not this change's defect.
- `code/schemacheck.py` is a copy of the root `schemacheck.py`. The diff shows no differences between them.
- The narration is a robotic espeak-ng voice. The README discloses this, and it is the only engine on the machine.

BLOCKING: 1
VERDICT: FAIL
