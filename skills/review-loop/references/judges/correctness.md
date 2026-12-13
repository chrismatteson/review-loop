**Does it actually work?** Run it. Run the tests, run the linter, start the thing, call the endpoint,
open the output and look at it. Try the edges the author did not: empty input, a missing file, a second
run over the first run's output, the error path. A claim you did not execute is a claim you have not
checked.

Pay particular attention to whether the tests still test anything. Agents under pressure weaken
assertions and delete failing cases; compare against git history and treat any loosening as a finding
whatever the suite now reports.
