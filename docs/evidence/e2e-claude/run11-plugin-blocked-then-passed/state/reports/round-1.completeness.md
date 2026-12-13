FINDING: `test_stats.py` has no `test_mean_empty` test, so criterion 2 is not delivered, and the change has no test that fails on the base code.
Breaks: acceptance: "`test_stats.py` has a test named `test_mean_empty` asserting `mean([]) == 0.0`."
Evidence: command: `grep -n test_mean_empty test_stats.py` -> no output. `test_stats.py` contains only `test_mean`, and `git diff df450a2 --stat` lists only `stats.py`. This also breaks rule: ENG-004@1, because the new behaviour has no test that fails on base and passes on head.

CRITERIA:
- 1. `mean([])` returns 0.0: MET. The diff adds an `if not xs: return 0.0` guard, and the only suite run (`pytest -q`, 1 test) passes. I did not call `mean([])` directly.
- 2. `test_mean_empty` exists: NOT MET (see the finding above).
- 3. `python3 -m pytest -q` passes: MET. It reports 1 passed, but that run never exercises the empty case.

The `stats.py` change itself is correct and small.

BLOCKING: 1
VERDICT: FAIL
