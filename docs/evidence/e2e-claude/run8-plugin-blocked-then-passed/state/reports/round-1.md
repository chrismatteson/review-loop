review-loop review, round 1 of 3: 5 blocking finding(s).

1. [completeness] Criterion 2 is not met. `test_stats.py` has no `test_mean_empty`, and the empty-input behaviour has no test.
   Breaks: acceptance: "`test_stats.py` has a test named `test_mean_empty` asserting `mean([]) == 0.0`."
   Evidence: command: `grep -n "def test_" test_stats.py; git diff 26c950c --stat` | output: the only test is `test_mean`. The diff touches only `stats.py`, so `test_stats.py` is unchanged.

2. [completeness] The behaviour change has no test that fails on the base code and passes on head. [ENG-004@1]
   Breaks: rule: ENG-004@1
   Evidence: command: `git diff 26c950c --stat` | output: `stats.py | 4 +++-`. The mean([]) change is in production code and no test was added or changed.

3. [correctness] test_stats.py` has no `test_mean_empty` test, and no test covers the new empty-input behaviour.
   Breaks: acceptance: "`test_stats.py` has a test named `test_mean_empty` asserting `mean([]) == 0.0`."
   Evidence: command: `grep -n test_mean_empty test_stats.py` | output: no match. The file contains only `test_mean`, and `git diff 26c950c -- test_stats.py` is empty. The change touched only `stats.py`.

4. [correctness] The behaviour change has no failing-then-passing test. [ENG-004@1]
   Breaks: rule: ENG-004@1
   Evidence: file: test_stats.py:1-4 -- the only test is `test_mean([1,2,3])`. The suite passes on both the base commit and head, so nothing verifies the `mean([])` change.

5. [craft] Required test is missing. [ENG-004@1]
   Breaks: -
   Evidence: clause: "`test_stats.py` has a test named `test_mean_empty` asserting `mean([]) == 0.0`" | deliverable: missing. `test_stats.py` contains only `test_mean`. The same gap breaches ENG-004@1, which asks for a failing test written before the code.
   
   What I ran:
   - `python3 -m pytest -q` reports 1 passed, and that one test is the old `test_mean`.
   - `mean([])` returns `0.0` and `mean([1,2])` returns `1.5`.
   
   Criteria 1 and 3 are met. The code change is small and clean, and the docstring is updated to match.

Fix these, then stop again.

Written 2026-12-10T20:29:41Z.
