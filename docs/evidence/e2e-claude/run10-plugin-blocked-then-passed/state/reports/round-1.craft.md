The change adds no test. Criterion 2 requires `test_mean_empty` in `test_stats.py`, and the file only has `test_mean`. ENG-004 (MUST) also requires a failing test first.

FINDING: Missing `test_mean_empty` (criterion 2, ENG-004@1)
Evidence: missing: test_stats.py::test_mean_empty
Evidence: clause: "`test_stats.py` has a test named `test_mean_empty` asserting `mean([]) == 0.0`" | deliverable: the test is absent. `git diff f86ecd3` touches only `stats.py`, and `pytest -q` reports "1 passed".

The code change itself is correct and clean: the guard is minimal, the docstring is updated, and `ruff check` passes. Criteria 1 and 3 are met. I did not run `mean([])` directly.

BLOCKING: 1
VERDICT: FAIL
