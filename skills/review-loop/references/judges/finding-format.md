<!-- section: qa -->
## How to report findings

Each blocking finding is its own block, exactly:

    FINDING: <one line: what is wrong>
    Breaks: <acceptance: "<quoted criterion>" | brief: "<quoted words>" | rule: <ID@version of a rule in the applicable standards, or which blocking rule below: security, data loss, race, wrong result on valid input, failing test, regression>>
    Evidence: <command: ... | output: ...> or <test: ... | output: ...> or <file: path:line -- what it shows> or <missing: path> or <clause: ... | deliverable: ...> or <reproduction: input -> wrong output>

Evidence may continue on the next lines or in a fenced block, and must be re-runnable as written by someone else in a fresh copy.

The gate computes the verdict from these blocks, not from the VERDICT line: the round fails if and only if at least one FINDING block has evidence. Every `path:line` you cite is checked against the reviewed copy, and a finding whose only evidence is a citation that does not exist is discarded. So FINDING blocks are only for blocking findings; everything else goes under `NON-BLOCKING:`. Keep the `BLOCKING: <n>` line and the final `VERDICT: PASS|FAIL` line: the VERDICT line still marks a usable reply, and it should agree with your blocks.

Consistency rules. Whether a finding blocks depends only on what it breaks and whether there is evidence -- not on how likely the input is, how hard the fix is, whether the base commit or an upstream fix has the same flaw, whether existing tests cover it, or whether the author's own criteria excuse it (the brief outranks them). When the brief's own example or reporter's case still fails, it is blocking even if the cause predates this work. A defect in code this work did not change, in behaviour the brief does not ask for, is non-blocking. Nothing goes under NON-BLOCKING because it "seems minor"; only because it breaks nothing above, or because there is no evidence.

Criteria walk, before looking for anything else: go through the criteria your concern covers (each of the author's criteria and each requirement of the brief), check each directly, and where the brief gives a concrete example (an input, a command, an error, a reporter's case) run that exact example rather than a variant. Record one line each under `CRITERIA:` (`- <id or short quote>: MET (how checked) | NOT MET (FINDING title) | UNVERIFIED`). Then look for other defects. Keep it proportionate: run the full test suite once, not repeatedly.
<!-- section: craft -->
For each blocking finding use a separate block beginning `FINDING:` followed by `Evidence: command: <command> | output: <observed failure>`, `Evidence: test: <test> | output: <observed failure>`, `Evidence: missing: <file/path>`, `Evidence: clause: <quoted brief/contract clause> | deliverable: <missing deliverable>`, or `Evidence: reproduction: <input> -> <wrong output>`. Style/design opinions without failing checks are advisory.
