Criterion 2 is not met: `test_stats.py` has no `test_mean_empty`, and the diff doesn't touch it. The commit "mean: return 0.0 for empty input" changed only `stats.py`.

I ran `python3 -m pytest -q` and it passed, but only one test ran, `test_mean`. Nothing exercises the empty-input change.

FINDING: the pinned criterion 2 asks for a test named `test_mean_empty`, and none exists. The empty-input behaviour is untested, which also breaks the test-first rule.
Evidence: missing: test_stats.py::test_mean_empty
Evidence: clause: "`test_stats.py` has a test named `test_mean_empty` asserting `mean([]) == 0.0`" | deliverable: the test is absent. `test_stats.py` contains only `test_mean`.
Rule: ENG-004@1. A behaviour change needs a test that fails against the base code and passes on head.
The fix is to add `test_mean_empty` asserting `mean([]) == 0.0`. It should fail on the base commit with `ZeroDivisionError` and pass on head.

What is fine:
- `stats.py` is correct. `mean([])` returns `0.0` and the docstring is updated. Criterion 1 holds, though I read the code rather than calling `mean([])`.
- `ruff check` is clean.

BLOCKING: 1
VERDICT: FAIL
