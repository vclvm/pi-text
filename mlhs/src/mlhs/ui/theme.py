"""The terminal's own colours, nothing else: no grey, no dim, no backgrounds, no syntax colours. What
stands out is bold (or underlined), which reads on any theme, light or dark.

The REPL prints with named styles (note, tool, ok, warn, err, mark, hint), Markdown with rich's
markdown.* styles: all of them are set here, so rich's own defaults (cyan on black for inline code,
coloured code blocks) never show. The input line's status bar gets no colours either (TOOLBAR).
"""

from __future__ import annotations

from rich.syntax import ANSISyntaxTheme
from rich.theme import Theme

STYLES = {
    # the REPL's own
    "note": "none", "tool": "none", "ok": "none", "hint": "none", "mark": "none",
    "warn": "bold", "err": "bold",
    # rich's Markdown
    "markdown.paragraph": "none", "markdown.text": "none", "markdown.em": "italic", "markdown.emph": "italic",
    "markdown.strong": "bold", "markdown.code": "bold", "markdown.code_block": "none",
    "markdown.block_quote": "none", "markdown.list": "none", "markdown.item": "none",
    "markdown.item.bullet": "bold", "markdown.item.number": "bold", "markdown.hr": "none",
    "markdown.h1.border": "none", "markdown.h1": "bold underline", "markdown.h2": "bold underline",
    "markdown.h3": "bold", "markdown.h4": "bold", "markdown.h5": "underline", "markdown.h6": "italic",
    "markdown.h7": "italic", "markdown.link": "underline", "markdown.link_url": "underline",
    "markdown.s": "strike", "markdown.table.border": "none", "markdown.table.header": "bold",
    "table.header": "bold", "table.footer": "bold", "table.cell": "none", "table.title": "bold",
    "rule.line": "none", "prompt": "none", "prompt.choices": "bold", "prompt.default": "bold",
}

CODE = ANSISyntaxTheme({})                       # code blocks as plain text in the terminal's colours

# prompt_toolkit's status bar (bottom toolbar) and completion menu, without colours of their own
TOOLBAR = {"bottom-toolbar": "noreverse", "bottom-toolbar.text": "noreverse",
           "completion-menu": "noreverse", "completion-menu.completion": "noreverse",
           "completion-menu.completion.current": "reverse", "completion-menu.meta.completion": "noreverse",
           "completion-menu.meta.completion.current": "reverse", "scrollbar.background": "noreverse",
           "scrollbar.button": "reverse"}


def theme() -> Theme:
    """Every one of rich's own named styles (repr.number, json.key, log.time…) made plain, then ours."""
    from rich.default_styles import DEFAULT_STYLES
    plain = {name: "none" for name in DEFAULT_STYLES if "." in name}
    return Theme({**plain, **STYLES})


def toolbar_style():
    from prompt_toolkit.styles import Style
    return Style.from_dict(TOOLBAR)


def ensure(console) -> None:
    """A console made elsewhere (tests, a caller) gets these styles if it has none of ours."""
    from rich.errors import MissingStyle
    try:
        console.get_style("note")
    except MissingStyle:
        console.push_theme(theme())
