# Naming

## Owner decisions

| Decision | Status |
|---|---|
| Product name | **Decided: `review-loop`** (owner, 2026-12-10) |
| Public repository owner/name | **Decided: `chrismatteson/review-loop`** (owner, 2026-12-12, in the passed-review triage of PR #226); manifests and README use it. The owner publishes it after merge |

**Working name: `review-loop`.** The owner chose it on 2026-12-10 ("the only name I've liked so far
has been review-loop"); it replaced the neutral placeholder `reviewloop`. Nothing is published or
reserved yet: no public repository, package or plugin listing exists. README and manifests name the
decided repository, `chrismatteson/review-loop`.

| Where | Spelling |
|---|---|
| Command, skill, plugin, marketplace, repo config dir | `review-loop` (`python3 <skill>/scripts/review-loop.py`, `.review-loop/`, `review-loop@review-loop`) |
| Python package and identifiers | `review_loop` |
| Environment variables | `REVIEW_LOOP_*` (`REVIEW_LOOP_STATE_DIR`, `REVIEW_LOOP_REVIEWER`) |

## Collisions

As checked by the operator on 2026-12-10, before the choice:

| Registry | Name | Status |
|---|---|---|
| PyPI | `review-loop` | free |
| PyPI | `reviewloop` | taken (PyPI normalises `-`, `_` and `.`, so `review_loop` is the same project as `review-loop`, not as `reviewloop`) |
| npm | `review-loop` | taken |
| GitHub | `hamelsmu/claude-review-loop` | exists, about 733 stars: a Claude Code review-loop plugin, the closest in purpose |
| GitHub | two `pi-review-loop` repositories | exist |

The name is descriptive rather than unique, so it needs an owner prefix wherever a namespace is
shared. Suggested disambiguators, none of them reserved:

- **Repository:** `chrismatteson/review-loop`, which keeps the bare name and is distinct from
  `hamelsmu/claude-review-loop` by owner and by having no host in the name.
- **npm**, only if an npm package is ever needed: the scoped `@chrismatteson/review-loop`.
- **PyPI:** `review-loop` is free today; nothing is published, so it is not held.
- **Plugin marketplaces:** a plugin is addressed as `review-loop@<marketplace>`, and the marketplace
  name is the repository's, so `review-loop@review-loop` only collides inside one user's own list.
  If that is a concern, rename the marketplace (not the plugin) to the owner, e.g.
  `review-loop@chrismatteson`.

## Alternative: the scored shortlist

Kept as the alternative if the working name is dropped, for instance because of the collisions above.
It was scored before `review-loop` was chosen, against the placeholder.

### Criteria

Each candidate gets a score from 1 (weak) to 3 (strong) on each criterion.

- **Says it:** a newcomer can guess what it does, which is to hold an agent's "done" until
  independent review against pinned criteria passes.
- **CLI:** short, one word, easy to type and say. It works as a command (`<name> review`) and
  as a directory (`.<name>/`).
- **Distinct:** unlikely to collide with existing tools or common words. This is judged from
  general knowledge only; no index or trademark search has been done.
- **Neutral:** no vendor or host branding, so it reads equally well on Claude Code, Codex and
  Antigravity.
- **Fit:** the metaphor matches the mechanism: a blocking gate, evidence-cited findings, rounds
  and escalation.

### Shortlist

| Name | Says it | CLI | Distinct | Neutral | Fit | Total | Note |
|---|---|---|---|---|---|---|---|
| **holdpoint** | 2 | 3 | 3 | 3 | 3 | **14** | In construction QA, a point work may not pass until an inspector signs it off. That is exactly a Stop hook |
| punchlist | 2 | 3 | 2 | 3 | 3 | 13 | The list of defects to close before acceptance; matches the findings list. Some existing project-management apps use the word |
| proofloop | 2 | 3 | 2 | 3 | 2 | 12 | Stresses evidence and rounds, but less clearly a gate |
| signoff | 3 | 3 | 1 | 3 | 2 | 12 | The clearest meaning, but a very common word, so collisions are likely |
| verdict-loop | 2 | 1 | 2 | 3 | 2 | 10 | The hyphenated CLI name is awkward, and the name is generic |
| acceptor | 1 | 3 | 1 | 3 | 2 | 10 | Ties to acceptance criteria, but clashes with networking and automata terms |

**Top pick: `holdpoint`.** It is one short word with a precise, little-used meaning that
matches the mechanism: the agent cannot pass the point until review signs off. `punchlist` is a
close second, if a name about the findings is preferred over one about the gate.

Before publishing, check the chosen name against PyPI, npm, GitHub, the Claude and Codex plugin
marketplaces, and trademarks.

## What a rename touches

A name has four spellings, `name-two`, `name_two`, `NAME_TWO` and `Name-two`, so a rename is one
command, run from the package root on a git checkout or a plain copy:

```sh
bash rename.sh review-loop NEW
bash checks.sh
```

`NEW` is lower-case words joined by hyphens (`holdpoint`, `punch-list`); the underscore form becomes
the Python package. `rename.sh` moves every path that contains the old name in either form, replaces
the four spellings in every text file, then runs `ruff format .`, because a name of another length
moves line breaks. `tests/test_packaging.py` runs it on a copy with a 2-letter and a hyphenated
12-letter name and checks that the old name is gone, that ruff passes, that the renamed command runs,
and that recorded evidence is unchanged. A much longer name can push a string or comment past the
110-character lint limit, which no formatter can wrap; `ruff check` names those lines, and they are
shortened by hand.

This covers:
- the `NAME` constant in `__init__.py` and the `scripts/NAME.py` command;
- the skill directory and `SKILL.md` `name`, which must match;
- the plugin and marketplace manifests and `hooks/hooks.json`;
- the `.NAME/` and state paths and the `NAME_*` variables;
- the docs, tests and benchmark fixtures.

It does not rewrite recorded evidence (`bench/runs/` and `docs/evidence/*/run*/`): those name what
ran at the time. Runs recorded before the rename to `review-loop` say `reviewloop`, and
`bench/report.py` reads them under the current name.

It does not rewrite this file either: the collisions and the choice above are about `review-loop`,
and would be false if the new name were substituted in. Update it by hand after a rename.
