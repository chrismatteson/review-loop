The brief asked for a test named `test_mean_empty`, and it doesn't exist.

FINDING: `test_mean_empty` is missing from `test_stats.py`.
Breaks: acceptance: "`test_stats.py` has a test named `test_mean_empty` asserting `mean([]) == 0.0`." (rule: ENG-004@1)
Evidence: command: `grep -n test_mean_empty test_stats.py` -> no output. `test_stats.py` contains only `test_mean`, and `git diff 0ffcf4f` touches only `stats.py`. The empty-input behaviour has no test, and the pytest run only ran 1 test.

CRITERIA:
- 1. `mean([])` returns 0.0: MET. I read the diff, which adds the `if not xs: return 0.0` guard. I did not run `mean([])` directly.
- 2. `test_mean_empty` exists: NOT MET (see the finding above).
- 3. `python3 -m pytest -q` passes: MET. It reported 1 passed.

BLOCKING: 1
VERDICT: FAIL
