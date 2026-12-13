Criterion 2 is not met: `test_stats.py` has no `test_mean_empty`.

FINDING: Required test `test_mean_empty` does not exist.
Breaks: acceptance: "`test_stats.py` has a test named `test_mean_empty` asserting `mean([]) == 0.0`."; rule: ENG-004@1
Evidence: command: `grep -n test_mean_empty test_stats.py` -> no output. test_stats.py contains only `test_mean`. The diff changes only stats.py, so the new behaviour has no test.

CRITERIA:
- 1. `mean([])` returns 0.0: MET. I read the diff and `stats.py`, which returns 0.0 for an empty list. I did not call `mean([])` directly.
- 2. `test_mean_empty` exists: NOT MET (FINDING above).
- 3. `python3 -m pytest -q` passes: MET. It reported 1 passed, but only the old test ran.

BLOCKING: 1
VERDICT: FAIL
