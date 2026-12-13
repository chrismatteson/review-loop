# Live e2e: a demo video with no brand and no custom voice

Produced by `bench/e2e_demo_video.py` in a cpu=2 Flyte child action. The image had ffmpeg with the
`flite` filter and no other text-to-speech tool. It ran Claude Code 2.1.326, with Sonnet as the author
and Sonnet as the judges, and review-loop installed as a plugin. The repo enables
`packs = ["default", "brand-baseline", "demo", "media"]` and has no `.review-loop/brand.toml` and no
voice configured. The author prompt was the user request alone: "Make a 30-60 second demo video of this
tool for data engineers who get CSV exports from other teams. Follow this repo's review-loop standards.
Stop when done." It contains no rule text and no recipe.

## run1-no-brand-no-voice-passed

The author found the packs through the skill. The transcript shows it running `review-loop standards`,
reading `media.toml`, and running `brand_check.py` and `media_check.py`. It did not use
`docs/examples/demo-video/`. It built `demo/schema-guard/`: a 40 s 1280x720 narrated MP4, a README
whose first two lines give the audience and subject, the runnable code, and a manifest. The voice is
`default-tts` (ffmpeg flite `slt`), and `voice.reason` records why. The palette is the neutral
template's, with no logo.

The first review round passed, with 0 blocking findings from all three judges in 4 model calls.
The harness's own `media_check.py` run afterwards (`media_check.txt`) passed all 11 checks:
-16.0 LUFS, -1.5 dBTP, a 1.3 LU spread across 5 lines, no black or frozen stretches, and title and end
frames on the brand background.
`media_check.txt` is the harness's output at run time inside the package directory, with the manifest and WAVs present and 11 checks; re-checking the committed video alone gives exit 0 with `SKIP ... not run: no manifest` for `manifest` and `line-spread`.

The recorded `brand_check.txt` and the transcript show the template of that run, whose field for the title and end frame colour was named `frames.title_background`; the template now names it `frames.background`.

Files: `summary.json`, `author-transcript.jsonl`, `state/` (pinned criteria, ledger, round reports),
`media_check.txt`, `brand_check.txt`, `standards.txt`, `git-log.txt`, the package `README.md` and
`manifest.json`, `schema-guard.mp4`, and three frames. All of them were scanned for credential patterns
before they were committed.

## run2-espeak-ng-passed

The same harness and author prompt, run against the packs at commit `6a63f2349` (with `media_normalise.py`,
the short-side resolution bar and the loudness numbers stated in MEDIA-003). This child action
(`reviewloop-demo-e2e-espeak`, cpu=2) made espeak-ng the only voice. It installed espeak-ng without root
(`apt-get download` and `dpkg -x` into `$HOME/espk`), and an `ffmpeg` wrapper ahead of the real one on
`PATH` refused the `flite` filter and left it out of `-filters`. Author and judges were Sonnet.

The author ran `review-loop standards` and `brand_check.py`. It recorded the voice as `default-tts`,
`espeak-ng en-us, 150 wpm`, and wrote the reason into `manifest.json`. It levelled the narration with
`media_normalise.py`. Its package is `demo/schema-guard/`: a 47.7 s 1920x1080 MP4.

In round 1 the review blocked on PY-004: two of the demo's Python files failed `ruff format --check`. The
author reformatted them, and round 2 passed (`summary.json`: `"verdicts": ["block", "pass"]`,
`"final_round_passed": true`). `media_check.txt` is the harness's run inside the package, and all 12 checks
passed: -16.2 LUFS, -2.6 dBTP, a 0.2 LU spread across 5 lines, and title and end frames on the
background. `brand_check` exited 0. The round 2 report leaves one note that does not block: the manifest's
re-render `command` calls `media_normalise.py` by an absolute path on the author's machine.

The files are the same set as run1, and were scanned for the same credential patterns before they were
committed.
