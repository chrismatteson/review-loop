review-loop review, round 1 of 4: 1 blocking finding(s).

1. [craft] ruff format --check` fails on the new demo code (PY-004@1, ENG-015@1, both MUST) [ENG-015@1, PY-004@1]
   Breaks: -
   Evidence: command: `ruff format --check demo` | output: "2 files would be reformatted": `demo/schema-guard/code/schemacheck.py` (lines 17-18 and 32) and `demo/schema-guard/code/test_demo.py` (line 12).
   The repo has no ruff config, so the default 88-column limit applies, and the author wrote lines up to about 100 columns. The fix is to run `ruff format demo/schema-guard/code`. The rendered slides and video may show the old line layout, so check whether they need re-rendering.

Not verifiable from the review copy (commit evidence a judge can check):
- [completeness] Whether the narration adds to the slides rather than reading them aloud (MEDIA-004). Whether any frame shows a mistake or harness artifact (MEDIA-005). I did not step through frames or compare lines against slide text. `media_check` passed its black, freeze and title/end-frame checks.

A judge said FAIL without an evidenced finding (it did not block):
- [completeness] completeness: VERDICT: FAIL without an evidenced finding

Non-blocking (no need to act):
- [completeness] The new demo code is not ruff-formatted, so the formatter check fails.
- [completeness] The base files `schemacheck.py` and `test_schemacheck.py` at the repo root also fail `ruff format --check`. That predates this work. Running `ruff format demo/schema-guard/code` would fix the demo files.
- [correctness] unevidenced: The two new Python files in `demo/schema-guard/code/` fail `ruff format --check`.
- [correctness] The repo's root `schemacheck.py` and `test_schemacheck.py` fail `ruff format --check` the same way. They predate this work, so that is not this change's defect.
- [correctness] `code/schemacheck.py` is a copy of the root `schemacheck.py`. The diff shows no differences between them.
- [correctness] The narration is a robotic espeak-ng voice. The README discloses this, and it is the only engine on the machine.
- [craft] `demo/schema-guard/code/schemacheck.py` is a near-copy of the root `schemacheck.py`, with a docstring on every function (the root's header-reading logic may differ). I did not diff the two files. This is ENG-002, a SHOULD, and a standalone showcase folder may reasonably carry its own copy.
- [craft] `assets/text/` holds 11 small text fragments (`h2.txt`, `cap.txt` and similar) with opaque names. They are the slide sources and are referenced by the manifest, so they are fine. The `slides_command` field describes the drawtext step only loosely, so re-rendering the slides is not exactly reproducible from the manifest.
- [craft] The two committed capture files are the real run output, and `test_demo.py` asserts that the program's output matches them. That ties the on-screen claims to the code.

The judges' full replies: /tmp/review-loop-e2e-demo-z9_asbzn/state/reports/round-1.completeness.md, /tmp/review-loop-e2e-demo-z9_asbzn/state/reports/round-1.correctness.md, /tmp/review-loop-e2e-demo-z9_asbzn/state/reports/round-1.craft.md

Fix these, then stop again.

Written 2026-12-13T20:19:39Z.
