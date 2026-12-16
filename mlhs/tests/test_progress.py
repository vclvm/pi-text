import io
import logging
import time

from rich.console import Console

from mlhs.agent import clean
from mlhs.ui import theme
from mlhs.ui.repl import Renderer


def renderer():
    return Renderer(Console(record=True, width=120, theme=theme.theme()))


def test_thinking_shows_how_long_how_much_and_its_last_words():
    r = renderer()
    r.begin()
    r("reasoning", "Let me look at the retry handler first. ")
    r.thinking_since -= 135
    r("reasoning", "The callback is dropped when the second attempt starts.")
    line, tail = r.status()
    assert line.startswith("thinking 2m15s, ") and "characters" in line
    assert tail.endswith("dropped when the second attempt starts.")
    from mlhs.ui.repl import thought_lines
    long = " ".join(f"word{i}" for i in range(400))
    shown = thought_lines(long)
    assert len(shown) == 3 and shown[0].startswith("  …") and shown[-1].rstrip().endswith("word399")
    r.last_event -= 40
    assert "nothing from the model for 40s" in r.status()[0]
    r("tool_start", {"name": "read", "summary": "read src/Retry.java"})
    out = r.c.export_text()
    assert "│ (thought 2m15s, 95 characters: /thoughts shows it)" in out
    assert r.thoughts_now().startswith("Let me look") and r.status()[1] == ""


def test_protocol_leftovers_never_show():
    assert clean("Opening the case.\n</mlhs_tool_call>\n\n\n</pi_tool_call>\nNext") == "Opening the case.\n\nNext"
    r = renderer()
    r.begin()
    r("text", "Opening the case and reading.\n</pi_tool_call>\n")
    r("tool_start", {"name": "case_open", "summary": "case: x"})
    r("text", "Done.</mlhs_tool_call>")
    r("turn_end", {"text": ""})
    out = r.c.export_text()
    assert "tool_call" not in out and "│ Opening the case and reading." in out and "Done." in out


def test_the_bridge_writes_nothing_on_the_terminal(tmp_path, capsys):
    from mlhs import bridge
    from mlhs.model import quiet_logging
    quiet_logging(tmp_path / "mlhs.log")
    logging.getLogger("mlhs.bridge").warning("recovering, asking again")
    assert capsys.readouterr().err == ""
    assert "recovering" in (tmp_path / "mlhs.log").read_text()
    assert not hasattr(bridge, "app")                        # no server made on import
