# AGENTS.md

- Run all checks: `bash checks.sh` (builds `.venv` from `requirements-dev.txt`, then pytest, ruff
  format and lint, mypy, shellcheck). It needs shellcheck, ffmpeg and ffprobe built with drawtext, and a
  TrueType font fontconfig can find, for example `sudo apt-get install ffmpeg fonts-dejavu-core shellcheck`
  (as in `.github/workflows/checks.yml`). Without them the media tests fail naming the missing tool; they do
  not skip. Tests alone: `.venv/bin/python -m pytest`.
- Layout: the logic is the Python package `skills/review-loop/scripts/review_loop/`; run it as
  `python3 skills/review-loop/scripts/review-loop.py <subcommand>`. Judge prompts and the default standards
  pack are in `skills/review-loop/references/`. Docs in `docs/`; the one README is `README.md`.
  Host manifests, and which host reads each:
  - `.claude-plugin/marketplace.json` and `.claude-plugin/plugin.json`: Claude Code (plugin marketplace
    and plugin manifest).
  - `hooks/hooks.json`: Claude Code, as the plugin's Stop hook (`${CLAUDE_PLUGIN_ROOT}`). Codex and
    Antigravity get their hooks from `review-loop install`, not from a manifest.
  - `.agents/plugins/marketplace.json`: Codex (`codex plugin marketplace add`); it points at the repo root.
  - `plugin.json` (repo root): the Codex plugin manifest that marketplace entry installs, skill only. It
    sits at the root because `docs/hosts.md` records no other location for it; move it only on evidence
    from a real Codex.
- Hard constraints:
  - Runtime is Python 3.11+ standard library only. Dev tools (pytest, ruff, mypy) are dev-only.
  - State lives outside the repo (`REVIEW_LOOP_STATE_DIR` overrides it in tests). Never write state
    under the reviewed repo.
  - The hook must never hang the agent or fail silently. An environment failure (git, engine, state
    I/O, corrupt state) allows the stop, recorded as unreviewed and shown to the human. A file the
    agent can fix (config, standards, judge list) blocks with the error. A bug in review-loop is not
    caught: the hook exits 1 with a traceback. Never add a broad `except`.
  - Run the checks as a non-root user: two tests remove a file's read permission, which root ignores.
  - `skills/review-loop/` must stay self-contained: copying that directory alone is a full install.
  - The product's working name is `review-loop` (docs/naming.md); rename with `bash rename.sh review-loop NEW`
    (`docs/naming.md`); it leaves the third-party names listed in `protected` in `rename.sh` (such as
    `hamelsmu/claude-review-loop`) as written. No other project's name appears in product, plugin or skill names.
  - Hand-written docs never spell a product name in a code span in a statement citing a recorded run:
    the Runs table in `bench/RESULTS.md` carries each run's recorded name.
