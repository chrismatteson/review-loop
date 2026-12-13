#!/usr/bin/env python3
"""Fake `node`, installed on PATH by the ux_render tests; ux_render.py runs it as `node ux_render.mjs CONFIG`.

Reads the config file ux_render.py passes and writes config["out"] in the shape ux_render.mjs writes.
Controlled by environment variables:

  FAKE_NODE_FINDING   when set, every page gets one contrast finding with this message
  FAKE_NODE_PIDS      append "<own pid>" here, then sleep for ten minutes (a render that never ends)
"""

import json
import os
import sys
import time
from pathlib import Path


def main() -> int:
    config = json.loads(Path(sys.argv[2]).read_text())
    pids = os.environ.get("FAKE_NODE_PIDS")
    if pids:
        with open(pids, "a") as handle:
            handle.write(f"{os.getpid()}\n")
        time.sleep(600)
    finding = os.environ.get("FAKE_NODE_FINDING")
    findings = [{"kind": "contrast", "selector": "p.note", "message": finding}] if finding else []
    results = [
        {"page": page["name"], "viewport": viewport, "findings": list(findings), "unmeasured": []}
        for page in config["pages"]
        for viewport in config["viewports"]
    ]
    Path(config["outDir"]).mkdir(parents=True, exist_ok=True)
    Path(config["out"]).write_text(
        json.dumps(
            {
                "results": results,
                "screenshots": [],
                "keyboardViewport": config["viewports"][-1],
                "reflowWidths": [320],
                "darkPages": [],
            }
        )
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
