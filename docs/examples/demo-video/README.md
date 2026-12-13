Audience: analytics engineers and data team leads deciding whether to add a nightly schema check to the pipelines behind their dashboards.
Subject: a nightly data-quality check compares each table with a saved contract (column names, types, nullability) and stops the dashboard refresh when they differ. The scenario in the video (a renamed `orders.customer_id`) is invented for illustration.

# Worked example: a demo video built and checked end to end

`schema-check-demo.mp4` is 40 seconds, 1920x1080: a title frame, four content slides and an end frame,
with narration. It was produced by `make_demo.py` with no brand file and no custom voice, and it passes
every check of `media_check.py` that applies to a video on its own (`CHECK.txt` is that output). `manifest` and
`line-spread` are `SKIP ... not run: no manifest` there: they need the full package that `make_demo.py out/` builds.

## How it was made

`python3 make_demo.py [OUT_DIR]` needs only Python 3.11+ and ffmpeg/ffprobe (built with the `drawtext`
filter). OUT_DIR defaults to `out/` here (git-ignored). Steps, in order:

1. **Brand.** `--brand`, else `.review-loop/brand.toml`, else the neutral template at
   `skills/review-loop/references/brand/brand.toml`. This run used the template, so the manifest lists
   every brand field as missing and no logo is shown.
2. **Slides.** Each slide is an ffmpeg `color` source with `drawtext` and `drawbox`, laid out on the
   template's 96 px safe margin, 8 px grid and type sizes. The font comes from `fc-match` for the brand's
   first family, then a few common paths, then ffmpeg's default; `--font` overrides. Text is read from
   files, so no character needs escaping.
3. **Narration.** One line per slide, one WAV per line in `assets/audio/`. Each line goes through
   `media_normalise.py`, which renders it with a gain and a peak limiter, measures the WAV it wrote and
   corrects until the line is inside -16 LUFS +/- 0.5 and at most -1.8 dBTP.
4. **Composite.** Slides are concatenated with each line padded to its slide's length, and the track gets
   the same gain and limiter, `-c:v libx264 -pix_fmt yuv420p -c:a aac -b:a 160k -movflags +faststart`. The
   bars are measured on the encoded MP4, so `make_demo.py` runs the composite, measures the file, adjusts the
   gain and runs it again until the file is inside the goal (at most 8 runs). The exact command of the last
   run is in `manifest.json` under `command`.
5. **Check.** `media_check.py` runs on the result; its output is written to `CHECK.txt` and the exit
   code of `make_demo.py` is media_check's.

## Which voice was used, and why

`espeak-ng` (voice `en`, a robotic voice), recorded in the manifest as `voice.source = "default-tts"`
and `voice.name = "espeak-ng:en"`. No `voice.tts_command` was configured, and neither macOS `say` nor
`piper` with a model was on the build machine, so `espeak-ng` was the best default voice available. The
voice order is: the brand's `tts_command`; else macOS `say`, `piper` (model from `$PIPER_MODEL` or
`~/.local/share/piper/*.onnx`), `espeak-ng`, ffmpeg's `flite` filter, in that order of preference; else a
silent video with the reason in `voice.reason`. Windows SAPI is not wired up in this script. A neural
voice sounds better: install `piper` and a model, or set `voice.tts_command` in your brand file, and rebuild.

## Files

- `make_demo.py`: the build script.
- `schema-check-demo.mp4`: the result (under 1 MB, so committed).
- `CHECK.txt`: `media_check.py` output for the video alone.
- The full package (slides, one WAV per narration line, `assets/manifest.json` with the exact composite
  command) is what `make_demo.py` writes to its output directory. It is not committed: the narration WAVs
  are about 3.5 MB, and a manifest committed without them would point at files that are not there
  (MEDIA-002). Rebuild it with `python3 make_demo.py out/`, then check it with the manifest
  (all 12 checks run, `manifest` and `line-spread` included):
  `python3 ../../../skills/review-loop/scripts/checks/media_check.py out/schema-check-demo.mp4 --manifest out/assets/manifest.json`.

Check the committed video alone (what `CHECK.txt` holds; `manifest` and `line-spread` are `not run: no manifest`) with:
`cd docs/examples/demo-video && python3 ../../../skills/review-loop/scripts/checks/media_check.py schema-check-demo.mp4 > CHECK.txt`
