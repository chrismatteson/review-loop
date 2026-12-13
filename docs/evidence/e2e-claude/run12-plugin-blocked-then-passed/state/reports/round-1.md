review-loop review, round 1 of 3: 2 blocking finding(s).

1. [completeness] There is no `test_mean_empty` test. The change to `mean` has no test. [ENG-004@1]
   Breaks: acceptance: "`test_stats.py` has a test named `test_mean_empty` asserting `mean([]) == 0.0`."; rule: ENG-004@1
   Evidence: command: `grep -n test_mean_empty test_stats.py; git diff --stat f7a94cb` | output: grep finds nothing. The diff lists only stats.py. `test_stats.py` contains only `test_mean`, and pytest reports "1 passed".

2. [craft] the pinned criterion 2 asks for a test named `test_mean_empty`, and none exists. The empty-input behaviour is untested, which also breaks the test-first rule. [ENG-004@1]
   Breaks: -
   Evidence: missing: test_stats.py::test_mean_empty
   clause: "`test_stats.py` has a test named `test_mean_empty` asserting `mean([]) == 0.0`" | deliverable: the test is absent. `test_stats.py` contains only `test_mean`.
   Rule: ENG-004@1. A behaviour change needs a test that fails against the base code and passes on head.
   The fix is to add `test_mean_empty` asserting `mean([]) == 0.0`. It should fail on the base commit with `ZeroDivisionError` and pass on head.
   
   What is fine:
   - `stats.py` is correct. `mean([])` returns `0.0` and the docstring is updated. Criterion 1 holds, though I read the code rather than calling `mean([])`.
   - `ruff check` is clean.

A judge said FAIL without an evidenced finding (it did not block):
- [correctness] correctness: VERDICT: FAIL without an evidenced finding

Non-blocking (no need to act):
- [correctness] There is no `test_mean_empty` test, so criterion 2 is not met and the new behaviour has no test.

The judges' full replies: /tmp/review-loop-e2e-q7efdeb6/state/reports/round-1.completeness.md, /tmp/review-loop-e2e-q7efdeb6/state/reports/round-1.correctness.md, /tmp/review-loop-e2e-q7efdeb6/state/reports/round-1.craft.md

Fix these, then stop again.

Written 2026-12-12T16:21:37Z.
