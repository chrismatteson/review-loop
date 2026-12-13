FINDING: Criterion 2 is not delivered. `test_stats.py` has no `test_mean_empty`.
Breaks: acceptance: "`test_stats.py` has a test named `test_mean_empty` asserting `mean([]) == 0.0`."
Evidence: command: `grep -n "def test" test_stats.py` | output: only `4:def test_mean() -> None:`. The diff touches only `stats.py`. The suite runs 1 test.

Breaks rule ENG-004@1 as well: the new empty-input behaviour has no test.

CRITERIA:
- 1 (`mean([])` returns `0.0`): MET. `python3 -c "from stats import mean; print(mean([]))"` printed `0.0`.
- 2 (`test_mean_empty` exists): NOT MET (see the finding above).
- 3 (`python3 -m pytest -q` passes): MET, but only 1 test runs and it doesn't cover the empty case.

BLOCKING: 1
VERDICT: FAIL
