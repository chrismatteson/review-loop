# UX product file

The optional `ux` standards pack (`packs = ["default", "ux"]`) judges a product against its declared users.
The scripts in `scripts/checks/` read those users from a product file, in TOML. They look for
`.review-loop/product.toml` first, then `product.toml` at the project root; `--product PATH` overrides both.
Run them from the project root with plain `python3`; `--help` on each lists its options.

```toml
[audience]
users = "Children learning to read"
age_band = "6-8"                # a range, "65+", "adult", or free text (then set under_13)
expertise = "novice"            # novice | intermediate | expert
reading_grade = 2               # integer 0..18
# under_13 = true               # needed only when age_band is not a range, "65+" or "adult"
main_task = "Create a world and walk into its first room"

[surfaces]
pages = ["site/index.html"]     # project-relative files or http(s) URLs to render
# text = ["report.md"]          # files a person reads (globs); their reading level is checked
# cli = "mytool"                # the command a person runs (one string, or a list of them)
# cli_invalid = ["--no-such-option"]   # arguments it must reject with a non-zero exit and a message
# cli_main = ["--version"]      # one successful run; [] runs the bare command
# viewports = ["320x640", "1280x800"]  # default 320x640, 390x844, 1280x800
# serve = "python3 -m http.server 8000"  # start a server for http(s) pages ...
# ready = "http://localhost:8000/"       # ... and the URL that answers once it is up
```

| Script | Needs | Reads |
| --- | --- | --- |
| `ux_audience.py` | nothing | `[audience]`, `[surfaces]` |
| `ux_walkthrough.py` | nothing | `[audience] main_task`, `<evidence-dir>/WALKTHROUGH.md` |
| `ux_reading_level.py` | node, Playwright and Chromium for `pages` only | `[audience] reading_grade`, `pages`, `text` |
| `ux_cli.py` | nothing | `[surfaces] cli`, `cli_invalid`, `cli_main` |
| `ux_render.py` (runs `ux_render.mjs`) | node, Playwright and Chromium | `pages`, `viewports`, the age band |

Exit codes: 0 pass or NOT APPLICABLE (no human-facing surface), 1 fail, 127 a required tool is missing
(never a pass). Install the browser tools with
`npm install --no-save playwright && npx playwright install chromium`.

`--evidence-dir DIR` (default `ux-evidence`, relative to the project root) is where `ux_render.py` writes
screenshots and `report.json` and where `ux_walkthrough.py` looks for `WALKTHROUGH.md`.
