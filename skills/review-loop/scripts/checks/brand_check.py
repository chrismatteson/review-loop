"""Report which brand.toml fields are not filled in, and check that the text colour pairs meet WCAG AA.

Usage: brand_check.py [brand.toml]. Without an argument the script reads `.review-loop/brand.toml` in the
current directory, and if that does not exist it checks the template itself.

The template at references/brand/brand.toml is the one place the neutral defaults live. A field that is
empty, or still equal to the template's value, is "not filled in" and the default is used. A colour pair is
checked with the effective colours (yours where filled, the default otherwise), because a good accent on
a default background can still be unreadable.

Exit 0: the file is readable (missing fields are information, not failure). Exit 1: a text colour pair
is below 4.5:1. Exit 2: the file does not exist, cannot be read or is not valid TOML, has an unknown key, a
value of the wrong type, or a value that cannot be used (a size of 0, a `tts_command` with an unclosed quote).
"""

import argparse
import re
import shlex
import sys
import tomllib
from collections.abc import Callable
from pathlib import Path
from typing import Any

# The skill is a plain copy the user does not own: importing a sibling must not leave __pycache__ in it.
sys.dont_write_bytecode = True

TEMPLATE = Path(__file__).resolve().parents[2] / "references" / "brand" / "brand.toml"
USER_BRAND = Path(".review-loop") / "brand.toml"
HEX_COLOUR = re.compile(r"#[0-9A-Fa-f]{6}")
AA_RATIO = 4.5
# (foreground, background) dotted names that are used as text on each other. The title and end text are
# drawn on frames.background, which may differ from palette.background.
TEXT_PAIRS = (
    ("palette.text", "palette.background"),
    ("palette.text", "palette.surface"),
    ("palette.muted", "palette.background"),
    ("palette.muted", "palette.surface"),
    ("palette.accent", "palette.background"),
    ("palette.text_on_accent", "palette.accent"),
    ("palette.text", "frames.background"),
    ("palette.muted", "frames.background"),
)
# The values load_brand refuses although their type is right, as (table, key): (what is required, test).
# A demo builder divides by, loops over and runs these, so a value that passes here must work there; a
# title or end longer than 20 s also fails the freeze bar in MEDIA-005.
POSITIVE_INT = ("a whole number above 0", lambda v: v > 0)
VALUE_RULES: dict[tuple[str, str], tuple[str, Callable[[Any], bool]]] = {
    ("type", "title_px"): POSITIVE_INT,
    ("type", "body_px"): POSITIVE_INT,
    ("type", "caption_px"): POSITIVE_INT,
    ("spacing", "base_px"): POSITIVE_INT,
    ("spacing", "max_measure_chars"): POSITIVE_INT,
    ("frames", "title_seconds"): POSITIVE_INT,
    ("frames", "end_seconds"): POSITIVE_INT,
    ("spacing", "safe_margin_px"): ("a whole number, 0 or more", lambda v: v >= 0),
    ("spacing", "scale"): (
        "a non-empty list of whole numbers above 0",
        lambda v: bool(v) and all(type(i) is int and i > 0 for i in v),
    ),
    ("voice", "tts_command"): (
        "empty, or a command (quotes closed) containing {text} and {out}",
        lambda v: not v or (is_splittable(v) and "{text}" in v and "{out}" in v),
    ),
}
# What an empty field with no template default falls back to, in words for the report. The first is
# resolved in load_brand; the others by the demo builder, which has the brand name, demo title and voices.
EMPTY_FALLBACKS = {
    "frames.background": "palette.background",
    "frames.end_text": "the brand name, else the demo title",
    "voice.tts_command": "the best default voice on the machine",
}


class BrandError(Exception):
    """The brand file cannot be used; the message says what to change."""


def is_splittable(command: str) -> bool:
    """Return True when shlex can split the command (a demo builder runs it that way, without a shell)."""
    try:
        shlex.split(command)
    except ValueError:
        return False
    return True


def load_toml(path: Path) -> dict[str, Any]:
    """Parse a TOML file, turning I/O and syntax errors into BrandError."""
    try:
        with path.open("rb") as handle:
            return tomllib.load(handle)
    except FileNotFoundError as error:
        raise BrandError(f"{path}: does not exist") from error
    except (
        OSError,
        ValueError,
    ) as error:  # ValueError covers bad TOML and bytes that are not UTF-8
        raise BrandError(f"{path}: cannot read as TOML: {error}") from error


def find_brand_file(explicit: Path | None) -> Path:
    """Return --brand if given, else the user's file if it exists, else the template."""
    if explicit is not None:
        return explicit
    return USER_BRAND if USER_BRAND.is_file() else TEMPLATE


def load_brand(path: Path) -> tuple[dict[str, dict[str, Any]], list[str]]:
    """Return the effective brand (defaults overlaid with the file) and the dotted names not filled in."""
    defaults = load_toml(TEMPLATE)
    given = load_toml(path)
    effective: dict[str, dict[str, Any]] = {}
    missing: list[str] = []
    for table in given:
        if table not in defaults:
            raise BrandError(
                f"{path}: unknown table [{table}]; known tables: {', '.join(defaults)}"
            )
    for table, fields in defaults.items():
        mine = given.get(table, {})
        if not isinstance(mine, dict):
            raise BrandError(f"{path}: {table} must be a table, written [{table}]")
        for key in mine:
            if key not in fields:
                raise BrandError(f"{path}: unknown key {table}.{key}; known: {', '.join(fields)}")
        effective[table] = {}
        for key, default in fields.items():
            value = mine.get(key, default)
            if type(value) is not type(default):
                name = type(default).__name__
                article = "an" if name[0] in "aeiou" else "a"
                raise BrandError(f"{path}: {table}.{key} must be {article} {name}, got {value!r}")
            if (table, key) in VALUE_RULES:
                required, usable = VALUE_RULES[table, key]
                if not usable(value):
                    raise BrandError(f"{path}: {table}.{key} must be {required}, got {value!r}")
            is_colour = table == "palette" or (table, key) == ("frames", "background")
            if is_colour and value and not HEX_COLOUR.fullmatch(value):
                raise BrandError(
                    f"{path}: {table}.{key} must be a colour like #1E2124, got {value!r}"
                )
            if value == "" or value == default:
                missing.append(f"{table}.{key}")
            # An empty colour means "use the default", the same as leaving the key out.
            effective[table][key] = default if value == "" else value
    # The one place a derived fallback is resolved: callers read the field and never test for empty.
    if not effective["frames"]["background"]:
        effective["frames"]["background"] = effective["palette"]["background"]
    return effective, missing


def parse_rgb(colour: str) -> tuple[int, int, int]:
    """Convert #RRGGBB to 0-255 channels."""
    return int(colour[1:3], 16), int(colour[3:5], 16), int(colour[5:7], 16)


def compute_luminance(colour: str) -> float:
    """Relative luminance as defined by WCAG 2.x."""

    def linearise_channel(channel: int) -> float:
        value = channel / 255
        return value / 12.92 if value <= 0.03928 else ((value + 0.055) / 1.055) ** 2.4

    red, green, blue = (linearise_channel(c) for c in parse_rgb(colour))
    return 0.2126 * red + 0.7152 * green + 0.0722 * blue


def compute_contrast(first: str, second: str) -> float:
    """WCAG contrast ratio between two #RRGGBB colours, 1.0 to 21.0."""
    lighter, darker = sorted((compute_luminance(first), compute_luminance(second)), reverse=True)
    return (lighter + 0.05) / (darker + 0.05)


def find_colour(brand: dict[str, dict[str, Any]], name: str) -> str:
    """Return the colour for a dotted name such as palette.text from the effective brand."""
    table, key = name.split(".")
    return str(brand[table][key])


def format_pair_name(name: str) -> str:
    """Name a colour in the report: palette colours by their short name, others (frames.*) in full."""
    return name.removeprefix("palette.")


def find_failing_pairs(brand: dict[str, dict[str, Any]]) -> list[tuple[str, str, float]]:
    """Return the text pairs below AA as (foreground, background, ratio); `brand` is the effective brand."""
    found = []
    for foreground, background in TEXT_PAIRS:
        ratio = compute_contrast(find_colour(brand, foreground), find_colour(brand, background))
        if ratio < AA_RATIO:
            found.append((foreground, background, ratio))
    return found


def main() -> int:
    """Print the report and return the exit code."""
    parser = argparse.ArgumentParser(description=(__doc__ or "").split("\n\n")[0])
    parser.add_argument(
        "brand", nargs="?", type=Path, help="brand.toml (default: .review-loop/brand.toml)"
    )
    path = find_brand_file(parser.parse_args().brand)
    try:
        brand, missing = load_brand(path)
        defaults = load_toml(TEMPLATE)
    except BrandError as error:
        print(f"brand_check: {error}", file=sys.stderr)
        return 2
    print(f"brand file: {path}")
    for name in missing:
        table, key = name.split(".")
        fallback = EMPTY_FALLBACKS.get(name) or repr(defaults[table][key])
        print(f"missing {name}: not filled in; using {fallback}")
    if not brand["logo"]["dark"] and not brand["logo"]["light"]:
        print("logo: none configured -- no logo will be shown; never draw one")
    for key in ("dark", "light"):
        logo = brand["logo"][key]
        if logo and not Path(logo).is_file():
            print(
                f"warning logo.{key}: {logo} does not exist (paths are relative to the current directory)"
            )
    failed = find_failing_pairs(brand)
    for foreground, background, ratio in failed:
        first, second = format_pair_name(foreground), format_pair_name(background)
        print(
            f"FAIL contrast {first} {find_colour(brand, foreground)} on {second} "
            f"{find_colour(brand, background)}: {ratio:.1f}:1, WCAG AA needs {AA_RATIO}:1; "
            f"change {first} or {second}"
        )
    if not failed:
        print(f"PASS contrast: all {len(TEXT_PAIRS)} text pairs reach {AA_RATIO}:1")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
