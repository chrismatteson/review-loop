Round 1's finding is fixed. `test_mean_empty` is now in `test_stats.py`.

What I ran:
- With head code, `python3 -m pytest -q` gives 2 passed.
- With the base `stats.py` swapped in, `test_mean_empty` fails with `ZeroDivisionError`. So the test fails on base and passes on head, which satisfies ENG-004@1.
- `test_mean` is unchanged, and no test was weakened or removed.

CRITERIA:
- 1 (`mean([])` returns `0.0`): MET. The head diff adds an `if not xs: return 0.0` guard, and the new test passes.
- 2 (`test_mean_empty` asserts `mean([]) == 0.0`): MET. I read the test in the file.
- 3 (pytest passes): MET. 2 passed.

I found nothing else wrong. The docstring matches the new behaviour.

BLOCKING: 0
VERDICT: PASS
