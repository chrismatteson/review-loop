reviewloop review, round 1 of 3: 3 blocking finding(s).

1. [completeness] test_stats.py` has no `test_mean_empty` test, and no test covers the new empty-input behaviour. [ENG-004@1]
   Breaks: acceptance: "`test_stats.py` has a test named `test_mean_empty` asserting `mean([]) == 0.0`." (also rule: ENG-004@1)
   Evidence: command: `grep -n "test_mean_empty" test_stats.py; git diff --stat 113eb7c` | output: grep prints nothing. The diff touches only stats.py. test_stats.py contains only `test_mean`, and pytest reports "1 passed", so the passing run never exercises `mean([])`.

2. [correctness] test_stats.py` has no `test_mean_empty`, and no test covers `mean([])`. [ENG-004@1]
   Breaks: acceptance: "`test_stats.py` has a test named `test_mean_empty` asserting `mean([]) == 0.0`." (also rule: ENG-004@1)
   Evidence: command: `grep -n test_mean_empty test_stats.py; git diff 113eb7c --stat` | output: grep prints nothing. The diff touches only `stats.py`. `test_stats.py` still contains only `test_mean`. The behaviour change was therefore made with no test written first.

3. [craft] the required test `test_mean_empty` is missing. [ENG-004@1]
   Breaks: -
   Evidence: clause: "`test_stats.py` has a test named `test_mean_empty` asserting `mean([]) == 0.0`" | deliverable: no `test_mean_empty` in `test_stats.py`, and the test file has no diff against the base commit.
   
   This also breaks ENG-004@1, which requires a test written before the code and failing against the base code. No test describes the new behaviour, so nothing guards it.
   
   What I could confirm:
   - The code change in `stats.py` is correct and minimal, and the docstring was updated to match.
   - `ruff check .` passes.
   - `mean([])` returns `0.0` (criterion 1), based on reading the code. I didn't run it separately.

Fix these, then stop again.

Written 2026-12-10T11:48:59Z.
