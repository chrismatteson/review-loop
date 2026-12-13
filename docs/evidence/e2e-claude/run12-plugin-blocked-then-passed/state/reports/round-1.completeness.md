Criterion 2 is not met. `test_stats.py` has no `test_mean_empty`, and the diff doesn't touch it. The code change itself works.

FINDING: There is no `test_mean_empty` test. The change to `mean` has no test.
Breaks: acceptance: "`test_stats.py` has a test named `test_mean_empty` asserting `mean([]) == 0.0`."; rule: ENG-004@1
Evidence: command: `grep -n test_mean_empty test_stats.py; git diff --stat f7a94cb` | output: grep finds nothing. The diff lists only stats.py. `test_stats.py` contains only `test_mean`, and pytest reports "1 passed".

CRITERIA:
- 1 (`mean([])` returns 0.0): MET. Running `mean([])` printed 0.0.
- 2 (`test_mean_empty` exists): NOT MET. See the finding above.
- 3 (`python3 -m pytest -q` passes): MET. It reports 1 passed, but that run doesn't cover the new behaviour.

BLOCKING: 1
VERDICT: FAIL
