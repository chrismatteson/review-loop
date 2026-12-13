Round 1 is fixed. `test_stats.py` now has `test_mean_empty`.

I ran the new test against the base `stats.py`, and it fails with `ZeroDivisionError`. With the head `stats.py`, both tests pass. That meets ENG-004@1.

CRITERIA:
- 1 (`mean([])` returns `0.0`): MET. I read the diff, and the test passes on head.
- 2 (test named `test_mean_empty` asserting `mean([]) == 0.0`): MET. It is at `test_stats.py:8` and asserts exactly that.
- 3 (`python3 -m pytest -q` passes): MET. The run on head shows 2 passed.

Nothing in the diff goes beyond the brief. The two changes are the empty-input guard in `stats.py` and the new test.

BLOCKING: 0
VERDICT: PASS
