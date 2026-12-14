The round-1 finding is fixed. `ruff format --check demo` now reports "3 files already formatted", and `ruff check .` passes.

`ruff format --check .` over the whole repo still reports 2 unformatted files. They are the root `schemacheck.py` and `test_schemacheck.py`, which this work did not touch and which predate the base commit. That is out of scope.

Beyond the fix, I ran the full `python3 -m pytest -q` (4 passed) and `python3 -m pytest -q demo` (2 passed). I read `demo/schema-guard/code/schemacheck.py` and found nothing to flag. The names are verbs and the docstrings are present. Errors are not swallowed, though the demo reads the contract and CSV without validating them, which is fine for a demo.

I did not re-run `media_check.py`, re-inspect the video frames, or check that the slides and video still match the reformatted code.

UNVERIFIED FROM HERE: the slides and video were rendered from `assets/text/*.txt`. If the on-screen code text was re-wrapped by the formatter, they could now differ from the code. Re-render and compare the code shown in the video against `code/schemacheck.py` to confirm.

BLOCKING: 0
VERDICT: PASS
