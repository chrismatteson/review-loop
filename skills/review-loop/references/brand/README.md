# Adding your brand

The demo and media tooling works with no brand file: it uses the neutral defaults in `brand.toml`
(dark grey background, near-white text, one teal accent, system fonts, no logo). Add your brand when you
want the video to look like yours. It takes a few minutes.

1. Copy the template into your repository:
   `mkdir -p .review-loop && cp <skill>/references/brand/brand.toml .review-loop/brand.toml`
2. Fill in the fields you have. Every field is commented `FILL IN:`; leave the rest as they are.
   The ones that matter most: `[brand] name`, the six `[palette]` colours, `[logo] dark`/`light`
   (paths to your official logo files), and `[voice] tts_command` if you have a voice you want used.
3. Run `python3 <skill>/scripts/checks/brand_check.py`. It lists every field you have not filled in
   with the default that will be used, and fails (exit 1) if a text colour pair is below WCAG AA (4.5:1).
   Exit 2 means the file does not exist or cannot be read, is not valid TOML, has an unknown key, a value of
   the wrong type, or a value that cannot be used (a size or a number of seconds of 0, an empty `scale`, a
   `tts_command` with an unclosed quote or without `{text}` and `{out}`); it names the field.

Notes:

- A field left empty, or still equal to the template value, counts as "not filled in".
- Logo paths are relative to the directory you run the checks from, normally the repository root.
- With no logo configured, no logo is shown. Never draw or approximate one: use the official file or none.
- `tts_command` is run without a shell; `{text}` is replaced by the line to speak and `{out}` by the WAV
  file to write. Leave it empty to use the best default voice on the machine, which the manifest records.
- `media_check.py` takes the title and end frame background from `frames.background`, else
  `palette.background`; pass `--brand PATH` to use a file elsewhere.
