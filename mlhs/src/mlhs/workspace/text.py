"""Reading the notes' text files: HTML comments (the
templates' hints) are left out, and a file with nothing but headings and empty bullets counts as
not written yet."""

from __future__ import annotations

import re

_COMMENT = re.compile(r"<!--.*?-->", re.S)
_EMPTY_BULLET = re.compile(r"^[-*]\s*([\w ]+:)?\s*$")


def meaningful(text: str) -> str:
    clean = re.sub(r"\n{3,}", "\n\n", _COMMENT.sub("", text)).strip()
    for line in clean.splitlines():
        line = line.strip()
        if line and not line.startswith("#") and not _EMPTY_BULLET.match(line):
            return clean
    return ""


def load(path: str, limit: int = 20_000) -> str:
    """The meaningful text of a file, cut at `limit` with a pointer to the rest; "" if none."""
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            text = meaningful(f.read())
    except (FileNotFoundError, IsADirectoryError, PermissionError):
        return ""
    return text if len(text) <= limit else f"{text[:limit]}\n… [cut: read {path} for the rest]"
