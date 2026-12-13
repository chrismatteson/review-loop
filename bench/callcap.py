#!/usr/bin/env python3
"""Count model calls, and optionally refuse past a cap, before running a reviewer command.

Usage: python3 bench/callcap.py --counter FILE [--cap N] -- <argv...>

Atomically adds one to the integer in FILE (created at 0), under an exclusive flock, so parallel
callers share one count. If `--cap N` is given and the new count would exceed N, it prints
`callcap: cap of N model calls reached` to stderr and exits 3 without running argv (the refused call
is not counted). Otherwise it replaces itself with argv, so stdin, stdout and the exit code are the
command's own. It never prints environment values. Standard library only.
"""

from __future__ import annotations

import argparse
import fcntl
import os
import sys

REFUSED = 3


def bump(counter: str, cap: int | None) -> int | None:
    """Add one to the count in `counter` and return the new count, or None if that would exceed `cap`."""
    # Not "a+": append mode would force every write to the end and break the rewrite below.
    fd = os.open(counter, os.O_RDWR | os.O_CREAT, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        text = os.read(fd, 64).decode().strip()
        count = int(text) + 1 if text else 1
        if cap is not None and count > cap:
            return None
        os.lseek(fd, 0, os.SEEK_SET)
        os.ftruncate(fd, 0)
        os.write(fd, str(count).encode())
        return count
    finally:
        os.close(fd)  # also drops the lock


def main(argv: list[str]) -> int:
    """Count one call, then run the command after `--`; return 3 if the cap refused it."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--counter", required=True, help="file holding the number of calls so far")
    parser.add_argument(
        "--cap", type=int, help="refuse a call that would be number N+1 (default: no cap)"
    )
    parser.add_argument("command", nargs=argparse.REMAINDER, help="-- then the command to run")
    args = parser.parse_args(argv)
    command = args.command[1:] if args.command[:1] == ["--"] else args.command
    if not command:
        parser.error("no command given after --")
    if bump(args.counter, args.cap) is None:
        print(f"callcap: cap of {args.cap} model calls reached", file=sys.stderr)
        return REFUSED
    os.execvp(command[0], command)  # does not return


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
