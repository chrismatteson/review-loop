FINDING: There is no `test_mean_empty` test, so criterion 2 is not met and the new behaviour has no test.
Breaks: acceptance: "`test_stats.py` has a test named `test_mean_empty` asserting `mean([]) == 0.0`."
Evidence: command: `grep -n test_mean_empty test_stats.py; git diff f7a94cb --stat` -> grep finds nothing. The diff touches only stats.py, and test_stats.py contains only `test_mean`. This also breaks rule: ENG-004@1, which requires a test for the new behaviour that fails on the base code and passes on head.

CRITERIA:
- 1. `mean([])` returns `0.0`: MET. I read the code in stats.py. I did not call `mean([])` directly. The `if not xs` guard returns 0.0.
- 2. `test_mean_empty` exists: NOT MET (see the finding above).
- 3. `python3 -m pytest -q` passes: MET. I ran it and got 1 passed. That result says nothing about the empty case, because no test covers it.

The code change in stats.py is correct and small.

BLOCKING: 1
VERDICT: FAIL
