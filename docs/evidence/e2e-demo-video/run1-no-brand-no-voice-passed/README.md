Audience: data engineers who receive CSV exports from other teams.
Subject: catching a renamed CSV column against a saved contract before the file is loaded (a showcase demo).

`schema-guard.mp4` (40 s, narrated) shows `schemacheck.py` passing a matching export and stopping one whose
`customer_id` column was renamed to `client_id`.

Run what the video shows, from this folder:

    cd code && python3 schemacheck.py orders_renamed.csv orders.contract.json

It prints `schema changed: column 'customer_id' is not where the contract expects it` and exits 1. With
`orders.csv` it prints `ok: 6 columns match the contract` and exits 0. The test: `python3 -m pytest -q test_demo.py`.

It checks header names and order only, not the values below the header.

## How the video was made

Composed, not screen-recorded: five slides (`assets/slides/*.png`, ffmpeg `drawtext` over a flat background,
text taken from the real run output), one narration file per slide (`assets/audio/*.wav`), and one ffmpeg
command that joins them, normalises loudness to -16 LUFS and adds a progress bar. `assets/manifest.json` holds
the audience, subject, sources, voice record and that exact command (run it from this folder).

Voice: no brand file or custom voice is configured, so the default text-to-speech applies. `espeak-ng`, `piper`
and `say` are not installed on this machine; the best available was ffmpeg's `flite` filter, voice `slt`. It is
synthetic and not neural. Colours, type sizes and margins are the neutral baseline defaults, no logo.
