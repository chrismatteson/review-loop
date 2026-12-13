#!/usr/bin/env python3
"""Fake reviewer engine, installed on PATH as `claude`, `codex` and `agy`.

Those three are byte-identical regular-file copies of this file (test_engines checks that they match);
the name it was run as is the engine it plays.

Reads the prompt (stdin; for agy, the file its `-p` instruction names, else stdin), works out which
judge it is for, and prints a canned reply. Controlled by environment variables:

  FAKE_LOG            append one JSON line per call (engine, judge, cwd, files, argv, prompt, the
                      REVIEW_LOOP_REVIEWER value and the names of every environment variable)
  FAKE_REPLY_DIR      directory holding `<judge>.txt` replies; a missing file means a passing reply
  FAKE_MODE           crash | hang | spawn | garbage for every judge; FAKE_MODE_<JUDGE> for one judge.
                      spawn starts a grandchild that sleeps for ten minutes, then hangs like hang
  FAKE_PIDS           with spawn: append "<own pid> <grandchild pid>" here once both are running
  FAKE_CODEX_LOGIN_EXIT   exit status of `codex login status`
  FAKE_WRITE_<JUDGE>  that judge writes this relative path in its working directory first; the other
                      judges wait a second before listing their files, so it exists by then
"""

import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

PASS_REPLY = "CRITERIA:\n- all criteria: MET (ran the tests)\n\nBLOCKING: 0\nVERDICT: PASS\n"


def main() -> int:
    engine = Path(sys.argv[0]).name
    args = sys.argv[1:]
    if engine == "codex" and args[:2] == ["login", "status"]:
        return int(os.environ.get("FAKE_CODEX_LOGIN_EXIT", "0"))
    prompt = sys.stdin.read()
    if engine == "agy" and "-p" in args:
        named = re.search(r"prompt in (.+) and follow it\.$", args[args.index("-p") + 1])
        if named and Path(named.group(1)).is_file():
            prompt = Path(named.group(1)).read_text(encoding="utf-8")
    match = re.search(r"You are the \*\*(\w+)\*\* reviewer", prompt)
    judge = match.group(1) if match else "custom"
    cwd = Path.cwd()
    write = os.environ.get(f"FAKE_WRITE_{judge.upper()}")
    if write:
        (cwd / write).write_text("written by a judge\n", encoding="utf-8")
    elif any(k.startswith("FAKE_WRITE_") for k in os.environ):
        time.sleep(1)
    files = sorted(
        str(p.relative_to(cwd))
        for p in cwd.rglob("*")
        if p.is_file() and ".git" not in p.relative_to(cwd).parts
    )
    log = os.environ.get("FAKE_LOG")
    if log:
        with open(log, "a", encoding="utf-8") as handle:
            record = {
                "engine": engine,
                "judge": judge,
                "cwd": str(cwd),
                "files": files,
                "reviewer_env": os.environ.get("REVIEW_LOOP_REVIEWER"),
                "env_names": sorted(os.environ),
                "argv": args,
                "prompt": prompt,
            }
            handle.write(json.dumps(record) + "\n")
    mode = os.environ.get(f"FAKE_MODE_{judge.upper()}") or os.environ.get("FAKE_MODE", "")
    if mode == "crash":
        print("fake engine crashed", file=sys.stderr)
        return 1
    if mode == "spawn":
        # Inherits stdout, like a real tool call: the runner must kill the group, not wait for EOF.
        child = subprocess.Popen(["sleep", "600"])
        with open(os.environ["FAKE_PIDS"], "a", encoding="utf-8") as handle:
            handle.write(f"{os.getpid()} {child.pid}\n")
        time.sleep(600)
    if mode == "hang":
        time.sleep(60)
    reply = "I looked at it and have thoughts.\n" if mode == "garbage" else PASS_REPLY
    reply_dir = os.environ.get("FAKE_REPLY_DIR")
    if reply_dir and not mode and (Path(reply_dir) / f"{judge}.txt").is_file():
        reply = (Path(reply_dir) / f"{judge}.txt").read_text(encoding="utf-8")
    if engine == "codex":
        Path(args[args.index("-o") + 1]).write_text(reply, encoding="utf-8")
    else:
        sys.stdout.write(reply)
    return 0


if __name__ == "__main__":
    sys.exit(main())
