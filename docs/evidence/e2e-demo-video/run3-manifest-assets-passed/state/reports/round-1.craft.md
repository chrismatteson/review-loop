The demo works and the media check passes, but two of its files fail the repo's format check, so I'm failing it.

**What I ran**
- `media_check.py schema-guard.mp4 --manifest assets/manifest.json`: every check passed. That covers container, size (43.5 s), resolution, manifest, loudness (-16.2 LUFS), true peak, line spread, black, freeze, title and end frames, and audio.
- `python3 -m pytest -q`: 4 passed.
- The documented command from the README. The renamed file printed the `customer_id` failure message and exited 1. I also read the committed ok capture, which says `ok: 6 columns match the contract`; I didn't run the unchanged file.
- `ruff check demo`: passed.
- `ruff format --check`: failed on two files.

The README's first two lines name the audience and subject, and the manifest has the required fields and its paths exist.

FINDING: `ruff format --check` fails on the new demo code (PY-004@1, ENG-015@1, both MUST)
Evidence: command: `ruff format --check demo` | output: "2 files would be reformatted": `demo/schema-guard/code/schemacheck.py` (lines 17-18 and 32) and `demo/schema-guard/code/test_demo.py` (line 12).
The repo has no ruff config, so the default 88-column limit applies, and the author wrote lines up to about 100 columns. The fix is to run `ruff format demo/schema-guard/code`. The rendered slides and video may show the old line layout, so check whether they need re-rendering.

NON-BLOCKING:
- `demo/schema-guard/code/schemacheck.py` is a near-copy of the root `schemacheck.py`, with a docstring on every function (the root's header-reading logic may differ). I did not diff the two files. This is ENG-002, a SHOULD, and a standalone showcase folder may reasonably carry its own copy.
- `assets/text/` holds 11 small text fragments (`h2.txt`, `cap.txt` and similar) with opaque names. They are the slide sources and are referenced by the manifest, so they are fine. The `slides_command` field describes the drawtext step only loosely, so re-rendering the slides is not exactly reproducible from the manifest.
- The two committed capture files are the real run output, and `test_demo.py` asserts that the program's output matches them. That ties the on-screen claims to the code.

BLOCKING: 1
VERDICT: FAIL
