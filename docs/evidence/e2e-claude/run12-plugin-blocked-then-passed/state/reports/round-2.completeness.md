Round 1's finding is fixed. `test_mean_empty` now exists in `test_stats.py` and asserts `mean([]) == 0.0`.

I checked it by running the suite on head and against the base `stats.py`:
- **On head:** `python3 -m pytest -q` gives 2 passed.
- **On base code:** with `stats.py` restored to `f7a94cb`, `test_mean_empty` fails with `ZeroDivisionError`. The test therefore pins the new behaviour, which ENG-004@1 requires.

CRITERIA:
- 1. `mean([])` returns `0.0`: MET. The test passes on head, and the diff shows an early `return 0.0` for an empty list.
- 2. `test_mean_empty` exists and asserts `mean([]) == 0.0`: MET. Both the diff and the test run show it.
- 3. `python3 -m pytest -q` passes: MET. 2 passed.

The diff touches only `stats.py` and `test_stats.py`, and nothing in it is outside the brief.

BLOCKING: 0
VERDICT: PASS
