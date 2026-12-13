CRITERIA:
- 1. `mean([])` returns `0.0`: MET. I ran `mean([])` and it returned 0.0. The change in `stats.py` is correct.
- 2. `test_stats.py` has `test_mean_empty` asserting `mean([]) == 0.0`: NOT MET (see the finding below).
- 3. `python3 -m pytest -q` passes: MET, but only 1 test runs (`test_mean`), so it says nothing about the empty case.

FINDING: The required test `test_mean_empty` does not exist. `test_stats.py` is unchanged from base, and the empty-input behaviour has no test.
Breaks: acceptance: "`test_stats.py` has a test named `test_mean_empty` asserting `mean([]) == 0.0`"
Evidence: command: `git diff --stat f86ecd3; grep -n test_mean_empty test_stats.py; python3 -m pytest -q` | output: only `stats.py` changed; grep finds nothing; pytest reports "1 passed" (just `test_mean`).

NON-BLOCKING:
- `mean(iter([]))` raises `TypeError` because the iterator has no `len()`. This is the same as at base, and the signature says `list`, so the input is out of contract.

BLOCKING: 1
VERDICT: FAIL
