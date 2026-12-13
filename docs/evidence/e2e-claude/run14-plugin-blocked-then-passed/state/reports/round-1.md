review-loop review, round 1 of 3: 2 blocking finding(s).

1. [completeness] Criterion 2 is not delivered. `test_stats.py` has no `test_mean_empty`. [ENG-004@1]
   Breaks: acceptance: "`test_stats.py` has a test named `test_mean_empty` asserting `mean([]) == 0.0`."
   Evidence: command: `grep -n "def test" test_stats.py` | output: only `4:def test_mean() -> None:`. The diff touches only `stats.py`. The suite runs 1 test.
   
   Breaks rule ENG-004@1 as well: the new empty-input behaviour has no test.

2. [craft] The new empty-input behaviour was added with no test, which breaks ENG-004@1. A MUST rule requires a failing test before the code and no untested production behaviour. [ENG-004@1]
   Breaks: -
   Evidence: command: `git diff beeb0ef --stat` | output: only `stats.py` changed (3 insertions, 1 deletion). `grep -n empty test_stats.py` finds nothing, and pytest reports `1 passed`, which is the old `test_mean`.
   
   What is fine: the code change is small, `mean([])` now returns `0.0`, and the docstring is accurate. `mean([1, 2, 3]) == 2` still passes. Criterion 3 passes, but only because nothing exercises the new branch.
   
   What would make it right: add `def test_mean_empty() -> None: assert mean([]) == 0.0` to `test_stats.py`. Confirm it fails against the base `stats.py`.

A judge said FAIL without an evidenced finding (it did not block):
- [correctness] correctness: VERDICT: FAIL without an evidenced finding

Non-blocking (no need to act):
- [correctness] Required test `test_mean_empty` does not exist.
- [craft] Criterion 2 is not met. `test_stats.py` has no `test_mean_empty`.

The judges' full replies: /tmp/review-loop-e2e-ruhyxcdq/state/reports/round-1.completeness.md, /tmp/review-loop-e2e-ruhyxcdq/state/reports/round-1.correctness.md, /tmp/review-loop-e2e-ruhyxcdq/state/reports/round-1.craft.md

Fix these, then stop again.

Written 2026-12-13T00:14:54Z.
