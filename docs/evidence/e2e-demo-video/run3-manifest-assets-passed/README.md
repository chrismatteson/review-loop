# Showcase demo for data engineers who receive CSV exports from other teams
Subject: checking a CSV header against a saved JSON contract to catch a renamed column before the load.

`schema-guard.mp4` (43 s) opens on the problem, shows the failing run first, then why it failed, then the passing run.

## Run what the video shows

From this folder:

    cd code && python3 schemacheck.py data/orders_renamed.csv data/orders.contract.json

It prints `schema changed: column 'customer_id' is not where the contract expects it` and exits 1. With `data/orders.csv` it prints `ok: 6 columns match the contract` and exits 0. The video wraps the failure message over three lines to fit the slide; the words are the same. Test: `python3 -m pytest -q code`.

## How the video was made

Five slides (ffmpeg `drawtext` over `assets/text/`) and five narration lines (`assets/audio/`) are composed by the ffmpeg command in `assets/manifest.json`; run it from this folder to re-render. Command output on the slides is from real runs, kept in `assets/capture/`.

Voice: default text-to-speech, `espeak-ng` voice en-us at 150 wpm. No brand file or custom voice is configured and espeak-ng is the only engine installed here, so it is a robotic voice. Each line was normalised to -16 LUFS. There is no music. Colours and type are the neutral brand defaults.
