The round-1 finding is fixed. Running `ruff format --check demo` now gives "3 files already formatted", and `ruff check demo` passes. `python3 -m pytest -q` passes (4 tests at the repo root, 2 from the demo folder).

The demo's `schemacheck.py` is a copy of the root file that differs only in line wrapping, which is what the formatter change produced. A copy is reasonable here because the demo folder has to be self-contained and shareable. The README starts with the audience and subject, says how the video was made, and gives one run command.

I found nothing else on craft. I did not re-run `media_check.py`, because that is another reviewer's concern.

BLOCKING: 0
VERDICT: PASS
