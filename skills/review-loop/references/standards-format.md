# Standards format

Standards are the rules the craft judge applies, and that correctness and completeness apply when
they are MUST rules. A rule is a small record, versioned so findings can cite exactly what they
checked.

## TOML schema

```toml
pack = "team"            # pack name
version = "2026.12"      # pack version (free text)

[[rule]]
id = "TEAM-001"          # stable ID
version = 1              # rule version; findings cite TEAM-001@1
level = "MUST"           # MUST (blocking when evidenced) or SHOULD (advisory)
title = "One line"
text = "The rule itself."
why = "The reason, so a judge can apply it sensibly."
check = "How a reviewer checks it: a command or a question with a yes/no answer."
```

`id`, `level` and `text` are required. `version` defaults to 1 and `title` to the first line of
`text`. `why` and `check` are strongly recommended: a rule without a check invites opinion. Bump
`version` when the meaning changes. Keep the ID.

A rule that does not validate is an error naming the file and the rule, and `review-loop standards`
and `pin` exit 2:

- `id` is a string of letters, digits, `.`, `_` and `-`, starting with a letter. An `@` belongs in
  `version`, not in the ID.
- `version` is an integer of 1 or more (not `true`). `level` is `MUST` or `SHOULD`.
- `title`, `text`, `why` and `check` are strings, and `text` is not empty.
- A rule has no other keys, and a pack has no top-level keys other than `pack`, `version` and
  `rule` (so `[[rules]]` is an error). An ID is defined once per file.

## Packs

A pack is a TOML file with `[[rule]]` entries. `packs` in config lists built-in names (resolved to
`references/standards/<name>.toml`, so `"default"` is `standards/default.toml`) or paths relative
to the config file.

Built-in packs: `default` (on unless `extend = false`), and the optional `ux`, `terraform`,
`brand-baseline`, `demo` and `media`, which are off until listed, e.g.
`packs = ["default", "demo", "media"]`. The README lists what each covers and which tools its checks need.

## Merging

Order: built-in defaults (`packs = ["default"]`), then user config, then repo config. Each layer
**adds** its packs unless it sets `extend = false`, which discards what was inherited. When the same
ID appears twice the later one wins. If the later one has a lower version, it still wins and
`review-loop standards` prints a warning. `disable` removes rules by ID (all versions) or `ID@version`;
an entry in any other form is an error, and one that matches no loaded rule is a warning.
Inline `[[standards.rule]]` entries are merged last.

`review-loop standards` prints the resolved set, one line per rule:
`ID@ver LEVEL title (source file)`. The judges get exactly this set.

## Factory markdown format

Markdown files in the flyte-agent-factory standards format also load, so existing standards
directories work unchanged. A rule is a heading, a one-paragraph rule text, then `Why:` and
`Check:` lines. The default version is 1; `## ID@2 MUST` sets version 2.

```markdown
## ENG-004 MUST
Write a failing test before the code.

Why: Prevents fake green.

Check: Do new tests fail against the base commit?
```

## Examples

### Replace the defaults entirely

```toml
# .review-loop/config.toml
[standards]
packs = ["standards/ours.toml"]
extend = false
```

### Add a team pack on top of the defaults

```toml
# ~/.config/review-loop/config.toml (applies to every repo of this user)
[standards]
packs = ["/home/me/standards/team.toml"]
```

### Disable one rule in one repo

```toml
# .review-loop/config.toml
[standards]
disable = ["ENG-009"]
```

### Add one inline rule

```toml
[[standards.rule]]
id = "REPO-001"
version = 1
level = "MUST"
title = "Migrations are reversible"
text = "Every migration ships a down step."
check = "Run each new migration up, down and up again."
```

### No standards at all

```toml
[standards]
packs = []
extend = false
```
