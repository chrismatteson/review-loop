review-loop review, round 1 of 3: 3 blocking finding(s).

1. [completeness] Criterion 2 is not delivered. `test_stats.py` has no `test_mean_empty`, and no test covers the empty-input behaviour. [ENG-004@1]
   Breaks: acceptance: "`test_stats.py` has a test named `test_mean_empty` asserting `mean([]) == 0.0`."
   Evidence: command: `grep -n test_mean_empty test_stats.py; python3 -m pytest -q` | output: grep prints nothing; pytest reports "1 passed", and that one test is `test_mean`. `test_stats.py` is unchanged from the base, and the changed-file list contains only `stats.py`.
   
   Also breaks rule ENG-004@1. The new empty-input branch has no test written for it.

2. [correctness] Required test `test_mean_empty` is missing, and the empty-input behavior has no test. [ENG-004@1]
   Breaks: acceptance: "`test_stats.py` has a test named `test_mean_empty` asserting `mean([]) == 0.0`." (also rule: ENG-004@1)
   Evidence: command: `grep -n test_mean_empty test_stats.py; python3 -m pytest -q` | output: grep prints nothing; pytest reports "1 passed", and the only test is `test_mean`. The diff changes only stats.py.

3. [craft] Required test is missing [ENG-004@1]
   Breaks: -
   Evidence: missing: test_stats.py::test_mean_empty. The criteria require this test to assert `mean([]) == 0.0`. The diff touches only `stats.py`, and `test_stats.py` still contains only `test_mean`.
   This also breaks ENG-004@1, which requires a failing test before the code. The empty-input behaviour has no test, so the passing run says nothing about it.
   To fix it, add `def test_mean_empty() -> None: assert mean([]) == 0.0`.
   
   What I ran:
   - `python3 -m pytest -q` gives "1 passed". That run only exercises `test_mean`.
   - I did not run `mean([])` directly. The code change in `stats.py` reads as correct: an empty list returns `0.0`, and the docstring is accurate. Criterion 1 is therefore likely met, but nothing tests it.

Fix these, then stop again.

Written 2026-12-11T00:04:16Z.
