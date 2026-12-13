Round 1 finding: fixed. `test_mean_empty` now exists in `test_stats.py`. I ran it against the base `stats.py`, where it fails with `ZeroDivisionError`. On head it passes, which is the failing-then-passing pattern ENG-004@1 asks for.

CRITERIA:
- 1. `mean([])` returns `0.0`: MET. The `if not xs: return 0.0` guard is in the diff, and the test passes.
- 2. `test_mean_empty` asserting `mean([]) == 0.0`: MET. Found with `grep -n "def test" test_stats.py`.
- 3. `python3 -m pytest -q` passes: MET. I got 2 passed.

The diff is limited to the two files and has no unrelated changes.

BLOCKING: 0
VERDICT: PASS
