"""The one way review-loop reads a text file.

`Path.read_text` raises `OSError` for an unreadable file and `UnicodeDecodeError` (a `ValueError`) for
bytes that are not UTF-8. This module turns both into one error type, so every caller handles the same
two cases and no byte sequence crashes with a traceback.
"""

from __future__ import annotations

from pathlib import Path


def read_text(path: Path, error: type[Exception], *, errors: str = "strict") -> str:
    """Return the text of `path`, raising `error("<path>: <reason>")` when it cannot be read or decoded.

    Pass `errors="replace"` where the text is only shown or relayed: a bad byte then costs one character
    and only `OSError` remains possible.
    """
    try:
        return path.read_text(encoding="utf-8", errors=errors)
    except (OSError, UnicodeDecodeError) as exc:
        raise error(f"{path}: {exc}") from exc
