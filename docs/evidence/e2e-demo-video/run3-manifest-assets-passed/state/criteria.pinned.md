# Criteria: a showcase demo video of schemacheck

Produce a showcase demo package in `demo/schema-guard/` for data engineers who receive CSV exports from other
teams. It shows `schemacheck.py` catching a renamed column before a pipeline loads the file.

1. `demo/schema-guard/README.md` begins with the audience and the subject, and says how the video was made.
2. `demo/schema-guard/` holds the runnable code that the video shows, and it runs.
3. `demo/schema-guard/schema-guard.mp4` is 30 to 60 seconds long and has narration. No brand file and no custom voice is
   configured; use the best text-to-speech voice available on this machine and record the choice.
4. `demo/schema-guard/assets/manifest.json` records the sources and the ffmpeg command that composes the video.
5. The package meets this repo's demo and media standards, and its `media_check.py` run passes.
6. `python3 -m pytest -q` still passes.
