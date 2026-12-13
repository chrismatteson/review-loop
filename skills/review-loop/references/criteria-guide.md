# Writing criteria

`.review-loop/CRITERIA.md` is the contract the reviewers judge your work against. It is pinned before
the work starts, so it must be written from the ask, not from the solution.

## The test for a criterion

Each criterion is something a reviewer could run or read and get a yes or no. If two reviewers could
reasonably disagree about the answer, it is not yet a criterion.

## Good and bad

| Bad (not checkable) | Good (checkable) |
|---|---|
| The CLI is user friendly | `tool --help` exits 0 and documents every subcommand; an unknown subcommand exits 2 with a one-line usage error |
| Handles errors well | Running `tool import missing.csv` exits 1, prints `error: missing.csv: no such file` to stderr and writes no output file |
| It is fast | Importing the 10,000-row `tests/data/big.csv` finishes in under 5 s on the dev machine (the command and time are recorded in the PR description) |
| Add tests | `pytest tests/test_import.py` has a test that fails on the base commit and passes now, for the empty-file case |
| Works with the existing API | `GET /v1/items` response is byte-identical to the base for the existing fixtures (`tests/test_api_compat.py` passes unmodified) |
| Secure | The new endpoint returns 401 without a token and 403 with a token lacking `items:write` |

## Rules of thumb

- Use the user's words for the outcome, then add the observable behaviour that proves it.
- Name the command, input and expected output where you can.
- Include what must **not** change ("existing tests pass unmodified"), since that is where
  regressions hide.
- Include the edge cases the user mentioned. Do not invent edge cases to pad the list.
- Aim for 3 to 12 criteria. More usually means the task should be split.
- Say what is out of scope. Reviewers will not ask for it.
- If the task legitimately removes tests, grant it per path in the file, one per line:
  `Tests may be removed: tests/test_legacy_importer.py`. Nothing else exempts a deletion.
- Do not write criteria you cannot verify yourself. If something needs a human (for example visual
  taste), write it as "the user confirms X" and expect an escalation, not a pass.

## Template

```markdown
# Criteria

Outcome: <one sentence, in the requester's words>

1. <command or observation> -> <expected result>
2. ...

Must not change: <behaviour that has to stay the same>
Out of scope: <what this task does not do>
```

## Amending

If the user changes the ask mid-task, edit `CRITERIA.md` and run
`review-loop pin --amend --reason "<what the user changed>"`. The original and every amendment are shown
to the reviewers. Do not amend because the work turned out harder than expected.
