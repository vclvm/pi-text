"""Streaming Markdown without a full-screen UI: the reply is printed block by block (a block ends at
a blank line outside a code fence), each rendered with rich once it is complete. Nothing is
redrawn, so the terminal's scrollback and selection stay as they are."""

from __future__ import annotations

import re

from rich.console import Console
from rich.markdown import Markdown

_FENCE = re.compile(r"^\s*(```|~~~)")


class MarkdownStream:
    def __init__(self, console: Console, code_theme: str = "ansi_light"):
        self.c = console
        self.code_theme = code_theme
        self.buffer = ""

    def feed(self, text: str) -> None:
        self.buffer += text
        cut = self._last_boundary(self.buffer)
        if cut:
            self._render(self.buffer[:cut])
            self.buffer = self.buffer[cut:]

    def flush(self) -> None:
        if self.buffer.strip():
            self._render(self.buffer)
        self.buffer = ""

    def _render(self, block: str) -> None:
        if block.strip():
            self.c.print(Markdown(block.strip("\n"), code_theme=self.code_theme, hyperlinks=False))
            self.c.print()

    @staticmethod
    def _last_boundary(text: str) -> int:
        """The end of the last complete block: after a blank line that is outside a code fence."""
        fenced, pos, last = False, 0, 0
        for line in text.splitlines(keepends=True):
            pos += len(line)
            if not line.endswith("\n"):
                break
            if _FENCE.match(line):
                fenced = not fenced
            elif not fenced and not line.strip():
                last = pos
        return last
