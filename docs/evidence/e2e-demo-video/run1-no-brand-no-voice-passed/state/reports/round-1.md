review-loop review passed in round 1.

Non-blocking notes:
- [completeness] `code/schemacheck.py` is a reformatted copy of the repo-root `schemacheck.py`: the line wrapping differs, the behaviour is the same. This is not drift now but could become it later.
- [completeness] The title and end-frame checks only verify the background colour. I read one slide (04) and it is legible, but I did not read all five.
- [correctness] `schemacheck.py` accepts extra trailing columns ("ok: 7 columns match"). The README states that it checks names and order only, so this is defensible.
- [correctness] Narration on slide 02 partly repeats the slide text.
- [craft] `schemacheck.py:35` prints `ok: N columns match the contract` using `len(header)`. A file with extra trailing columns passes, and the message reports the file's column count, not the contract's. The README states the check is header-only, so this is a nit. Printing `len(contract)`, or flagging extra columns, would be more accurate.
- [craft] `README.md` says "(a showcase demo)" at the end of line 2, not as the kind up front. That is acceptable.
- [craft] The manifest `command` has awkward `'"'"'` quoting inside the overlay expression. It is shell-valid, but it is hard to read.

The judges' full replies: /tmp/review-loop-e2e-demo-zl60v1bo/state/reports/round-1.completeness.md, /tmp/review-loop-e2e-demo-zl60v1bo/state/reports/round-1.correctness.md, /tmp/review-loop-e2e-demo-zl60v1bo/state/reports/round-1.craft.md

Written 2026-12-13T04:00:08Z.
