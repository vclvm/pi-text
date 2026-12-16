import asyncio
import re

from rich.console import Console
from rich.markdown import Markdown

from mlhs.commands import load_commands
from mlhs.ui import theme
from mlhs.ui.markdown import MarkdownStream
from mlhs.ui.repl import Repl
from test_agent import Router, make_agent

COLOUR = re.compile(r"\x1b\[[0-9;]*(?:3[0-9]|4[0-9]|9[0-7]|10[0-7]|2)(?:;[0-9;]*)?m")   # fg, bg, dim


def colours(text: str) -> list[str]:
    """SGR codes that set a colour, a background or dim (bold 1, italic 3, underline 4 are fine)."""
    found = []
    for m in re.finditer(r"\x1b\[([0-9;]*)m", text):
        for code in filter(None, m.group(1).split(";")):
            n = int(code)
            if n == 2 or 30 <= n <= 49 or 90 <= n <= 107:
                found.append(m.group(0))
    return found


def console():
    return Console(record=True, width=100, force_terminal=True, color_system="truecolor", theme=theme.theme())


def test_no_colour_dim_or_background_from_the_repl(tmp_path):
    c = console()
    agent = make_agent(tmp_path, Router([[("read", {"path": "src/App.java"})], "done"]))
    repl = Repl(agent, load_commands(), console=c)
    asyncio.run(repl.turn("go"))
    repl.say("a note")
    repl.say("a warning", "warn")
    assert colours(c.export_text(styles=True)) == []
    asyncio.run(agent.model.close())


def test_no_colour_in_markdown_code_or_tables():
    c = console()
    md = MarkdownStream(c)
    md.feed("# Title\n\nUse `inline code` and **bold**, see [a link](https://x.example).\n\n"
            "```java\nclass App { int x = 1; }\n```\n\n| a | b |\n|---|---|\n| 1 | 2 |\n\n> quoted\n\n- one\n- two\n")
    md.flush()
    out = c.export_text(styles=True)
    assert "class App" in out and "inline code" in out
    assert colours(out) == []


def test_the_status_bar_has_no_colours_of_its_own():
    style = theme.toolbar_style()
    attrs = style.get_attrs_for_style_str("class:bottom-toolbar class:bottom-toolbar.text")
    assert not attrs.reverse and not attrs.color and not attrs.bgcolor
