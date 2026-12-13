# Criteria: mean() handles empty input

1. `mean([])` returns `0.0` instead of raising `ZeroDivisionError`.
2. `test_stats.py` has a test named `test_mean_empty` asserting `mean([]) == 0.0`.
3. `python3 -m pytest -q` passes.
