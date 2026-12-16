"""Colours that read on the terminal's own background.

The background: `ui.background` in the config or MLHS_BACKGROUND (light, dark, plain, auto); auto
asks the terminal (OSC 11: most terminals answer with their background colour), then COLORFGBG;
when neither tells, "plain": no grey and no backgrounds at all, only the terminal's own text colour
and bold, which reads on any theme.

The REPL uses named styles only: note (secondary text), tool (a tool call), ok, warn, err, mark
(the harness's own notes), hint (what reached the agent); Markdown's code blocks get the ANSI
theme matching the background (they use the terminal's palette, no background of their own).
"""

from __future__ import annotations

import os
import re
import select
import sys

from rich.theme import Theme

STYLES = {
    "dark": {"note": "grey62", "tool": "cyan", "ok": "green", "warn": "yellow", "err": "red",
             "mark": "magenta", "hint": "green"},
    "light": {"note": "grey35", "tool": "blue", "ok": "dark_green", "warn": "dark_orange3", "err": "red3",
              "mark": "dark_magenta", "hint": "dark_green"},
    "plain": {"note": "none", "tool": "bold", "ok": "none", "warn": "bold", "err": "bold",
              "mark": "bold", "hint": "none"},
}
CODE = {"dark": "ansi_dark", "light": "ansi_light", "plain": "ansi_light"}


def _luminance(r: float, g: float, b: float) -> float:
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def parse_osc11(reply: str) -> str | None:
    """"light"/"dark" from a terminal's answer to OSC 11 (rgb:RRRR/GGGG/BBBB, 1-4 hex digits each)."""
    m = re.search(r"rgba?:([0-9a-fA-F]{1,4})/([0-9a-fA-F]{1,4})/([0-9a-fA-F]{1,4})", reply)
    if not m:
        return None
    r, g, b = (int(x, 16) / (16 ** len(x) - 1) for x in m.groups())
    return "light" if _luminance(r, g, b) > 0.5 else "dark"


def from_colorfgbg(value: str) -> str | None:
    """COLORFGBG="15;0": the last number is the background's palette index."""
    try:
        bg = int(value.split(";")[-1])
    except (ValueError, IndexError):
        return None
    if bg in (7, 15):
        return "light"
    return "dark" if 0 <= bg <= 8 else None


def ask_terminal(timeout: float = 0.2) -> str | None:
    """Ask the terminal for its background colour (OSC 11); None when it doesn't answer in time."""
    if not (sys.stdin.isatty() and sys.stdout.isatty()):
        return None
    try:
        import termios
        import tty
    except ImportError:
        return None
    fd = sys.stdin.fileno()
    try:
        old = termios.tcgetattr(fd)
    except termios.error:
        return None
    reply = b""
    try:
        tty.setraw(fd)
        os.write(sys.stdout.fileno(), b"\x1b]11;?\x1b\\")
        while True:
            ready, _, _ = select.select([fd], [], [], timeout)
            if not ready:
                break
            reply += os.read(fd, 64)
            if reply.endswith((b"\x07", b"\x1b\\")) or len(reply) > 200:
                break
    except OSError:
        return None
    finally:
        termios.tcsetattr(fd, termios.TCSADRAIN, old)
    return parse_osc11(reply.decode("ascii", errors="ignore"))


def background(setting: str = "") -> str:
    setting = (os.environ.get("MLHS_BACKGROUND") or setting or "auto").lower()
    if setting in STYLES:
        return setting
    return ask_terminal() or from_colorfgbg(os.environ.get("COLORFGBG", "")) or "plain"


def theme(name: str) -> Theme:
    return Theme(STYLES.get(name, STYLES["plain"]))


def ensure(console) -> None:
    """A console made elsewhere (tests, a caller) gets the plain styles if it has none of ours."""
    from rich.errors import MissingStyle
    try:
        console.get_style("note")
    except MissingStyle:
        console.push_theme(theme("plain"))
