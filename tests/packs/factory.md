# engineering

## ENG-001 SHOULD
Use a widely used library whenever one covers the need.

Why: Hand-rolled code is a common anti-pattern.

Check: Can you find a library that does the same job?

Enforced: judgement

## ENG-004@2 MUST
Write a failing test before the code; never delete or skip a test.

Why: Fake green.

Check: Look at the diff.

Enforced: check factory:fail-to-pass
