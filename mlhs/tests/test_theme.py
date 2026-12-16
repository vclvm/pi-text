import asyncio

from rich.console import Console

from mlhs.commands import load_commands
from mlhs.ui import theme
from mlhs.ui.repl import Repl
from test_agent import Router, make_agent


def test_background_from_the_terminal_and_the_environment(monkeypatch):
    assert theme.parse_osc11("\x1b]11;rgb:ffff/ffff/ffff\x1b\\") == "light"
    assert theme.parse_osc11("\x1b]11;rgb:1e1e/1e1e/2e2e\x07") == "dark"
    assert theme.parse_osc11("\x1b]11;rgb:fd/f6/e3\x07") == "light"           # Solarized light, 2 digits
    assert theme.parse_osc11("garbage") is None
    assert theme.from_colorfgbg("0;15") == "light" and theme.from_colorfgbg("15;0") == "dark"
    assert theme.from_colorfgbg("15;default") is None
    monkeypatch.setattr(theme, "ask_terminal", lambda: None)
    monkeypatch.delenv("COLORFGBG", raising=False)
    monkeypatch.delenv("MLHS_BACKGROUND", raising=False)
    assert theme.background("auto") == "plain"                                # nobody tells: plain
    monkeypatch.setenv("COLORFGBG", "0;15")
    assert theme.background("") == "light"
    monkeypatch.setattr(theme, "ask_terminal", lambda: "dark")
    assert theme.background("auto") == "dark"
    assert theme.background("light") == "light"                               # the config wins over asking
    monkeypatch.setenv("MLHS_BACKGROUND", "plain")
    assert theme.background("light") == "plain"                               # the environment over the config


def test_no_grey_and_no_backgrounds_in_plain_and_light():
    for name in ("plain", "light"):
        styles = theme.STYLES[name]
        assert all("on " not in v and "dim" not in v for v in styles.values())
    assert theme.STYLES["plain"]["note"] == "none"


def test_the_repl_prints_with_the_named_styles(tmp_path):
    console = Console(record=True, width=120, force_terminal=True, color_system="truecolor",
                      theme=theme.theme("light"))
    agent = make_agent(tmp_path, Router([[("read", {"path": "src/App.java"})], "done"]))
    repl = Repl(agent, load_commands(), console=console)
    asyncio.run(repl.turn("go"))
    out = console.export_text(styles=True, clear=False)
    assert "\x1b[2m" not in out                                               # no dim anywhere
    assert "read src/App.java" in console.export_text()
    asyncio.run(agent.model.close())
