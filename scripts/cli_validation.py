"""Argparse-compatible validation for shared CLI options."""

import argparse
import datetime as dt


VALID_SOURCES = (
    "opencode",
    "copilot",
    "devin",
    "claude",
    "codex",
    "antigravity",
    "gemini",
    "cursor",
    "windsurf",
)


def validate_year(value: object) -> str:
    """Validate and normalize a year CLI value."""
    text = str(value).strip().lower()
    if text in ("last365", "365", "all"):
        return text
    if text.isascii() and text.isdigit() and len(text) == 4:
        year = int(text)
        if 1970 <= year <= dt.date.today().year:
            return text
    raise argparse.ArgumentTypeError(
        "year must be YYYY from 1970 through "
        f"{dt.date.today().year}, or one of: last365, 365, all"
    )


def validate_sources(value: object) -> list[str]:
    """Validate and de-duplicate a comma-separated source list."""
    text = str(value).strip()
    if text == "all":
        return ["all"]

    valid = set(VALID_SOURCES)
    seen_invalid = set()
    invalid = []
    result = []
    for raw in text.split(","):
        key = raw.strip()
        if not key:
            continue
        if key not in valid:
            if key not in seen_invalid:
                invalid.append(key)
                seen_invalid.add(key)
            continue
        if key not in result:
            result.append(key)
    if invalid:
        raise argparse.ArgumentTypeError(
            f"invalid source(s): {', '.join(invalid)} "
            f"(valid: {', '.join(VALID_SOURCES)})"
        )
    if not result:
        return ["all"]
    return result
