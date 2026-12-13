Round 1's blocking finding is fixed. `test_stats.py` now has `test_mean_empty`, which asserts `mean([]) == 0.0`.

I ran it three ways:
- **Head:** `python3 -m pytest -q` reports 2 passed.
- **Base `stats.py`:** the new test fails with `ZeroDivisionError: division by zero`, so it describes the new behaviour (ENG-004@1). I restored `stats.py` afterwards and `git status` is clean.
- **Lint and format:** `ruff check` and `ruff format --check` both pass.

The change is small and clean:
- The `if not xs` guard is minimal and the docstring reflects it.
- There are no new files, and I found nothing else to flag on craft.

BLOCKING: 0
VERDICT: PASS
