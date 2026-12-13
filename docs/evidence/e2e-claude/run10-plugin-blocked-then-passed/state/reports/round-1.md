review-loop review, round 1 of 3: 3 blocking finding(s).

1. [completeness] Criterion 2 is not delivered. `test_stats.py` has no `test_mean_empty`, and the diff since base touches only `stats.py`. [ENG-004@1]
   Breaks: acceptance: "`test_stats.py` has a test named `test_mean_empty` asserting `mean([]) == 0.0`."
   Evidence: command: `grep -n test_mean_empty test_stats.py; python3 -m pytest -q` | output: grep prints nothing, and pytest reports "1 passed", which is only the existing `test_mean`. The same gap breaks rule ENG-004@1, because no test describes the new behaviour and so none fails against the base code.

2. [correctness] The required test `test_mean_empty` does not exist. `test_stats.py` is unchanged from base, and the empty-input behaviour has no test.
   Breaks: acceptance: "`test_stats.py` has a test named `test_mean_empty` asserting `mean([]) == 0.0`"
   Evidence: command: `git diff --stat f86ecd3; grep -n test_mean_empty test_stats.py; python3 -m pytest -q` | output: only `stats.py` changed; grep finds nothing; pytest reports "1 passed" (just `test_mean`).

3. [craft] Missing `test_mean_empty` (criterion 2, ENG-004@1) [ENG-004@1]
   Breaks: -
   Evidence: missing: test_stats.py::test_mean_empty
   clause: "`test_stats.py` has a test named `test_mean_empty` asserting `mean([]) == 0.0`" | deliverable: the test is absent. `git diff f86ecd3` touches only `stats.py`, and `pytest -q` reports "1 passed".
   
   The code change itself is correct and clean: the guard is minimal, the docstring is updated, and `ruff check` passes. Criteria 1 and 3 are met. I did not run `mean([])` directly.

Non-blocking (no need to act):
- [correctness] `mean(iter([]))` raises `TypeError` because the iterator has no `len()`. This is the same as at base, and the signature says `list`, so the input is out of contract.

The judges' full replies: /tmp/review-loop-e2e-6_3qqzvn/state/reports/round-1.completeness.md, /tmp/review-loop-e2e-6_3qqzvn/state/reports/round-1.correctness.md, /tmp/review-loop-e2e-6_3qqzvn/state/reports/round-1.craft.md

Fix these, then stop again.

Written 2026-12-12T03:17:01Z.
