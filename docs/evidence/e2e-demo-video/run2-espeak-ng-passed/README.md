Audience: data engineers who receive CSV exports from other teams and load them into pipelines.
Subject: catching a renamed column in a CSV export before the pipeline loads it (showcase demo, `schemacheck.py`).

`schema-guard.mp4` (47.7 s, narrated) shows the check failing on a renamed column, passing on a good export,
and what the contract file holds.

## Run it

    python3 schemacheck.py data/orders_renamed.csv data/orders.contract.json

It prints `schema changed: column 'customer_id' is not where the contract expects it` and exits 1. With
`data/orders.csv` it prints `ok: 6 columns match the contract` and exits 0. It compares column names and order
only, not types or values. The data in `data/` is a small orders export, so the video shows the real output.

Test: `python3 -m pytest -q` (from this folder or the repository root) runs the demo end to end.

## How the video was made

Composed, not recorded: five slides (`assets/slides/`, drawn with ffmpeg `drawtext` from `assets/text/`), one
narration file per slide (`assets/audio/`), and one ffmpeg command, kept in `assets/manifest.json`, that joins
them. The on-screen output in `assets/text/run_*.txt` is the real output of the command above. The narration
adds context the slides do not carry.

Voice: no brand file or custom voice is configured, so the narration uses the default text-to-speech voice,
`espeak-ng` (`en-us`, 150 words per minute). It is the only text-to-speech engine on this machine, so it is the
best available here, and it sounds synthetic. Each narration line and the finished video are set to -16 LUFS
with the review-loop `media_normalise.py`; `media_check.py` passes on the result. To change a slide or line,
edit the source, regenerate that file, and run the manifest `command` again.
