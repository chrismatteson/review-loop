Criterion 2 is not met: `test_stats.py` has no `test_mean_empty`. The diff only touches `stats.py`, so the test was never added. ENG-004 also requires a test that fails against the base code.

FINDING: No `test_mean_empty` test exists in `test_stats.py`.
Breaks: acceptance: "`test_stats.py` has a test named `test_mean_empty` asserting `mean([]) == 0.0`."
Evidence: command: `grep -n test_mean_empty test_stats.py` | output: nothing. `test_stats.py` contains only `test_mean`, and the diff against df450a2 changes only `stats.py`. This also breaks rule: ENG-004@1, because the new behaviour has no failing-first test.

CRITERIA:
- 1. `mean([])` returns `0.0`: MET. I ran `mean([])` and got `0.0`, and `mean([1,2])` still gives `1.5`.
- 2. `test_mean_empty` exists: NOT MET (see FINDING above).
- 3. `python3 -m pytest -q` passes: MET. It reported 1 passed, but that run doesn't exercise the empty case.

BLOCKING: 1
VERDICT: FAIL
