import asyncio

from rich.console import Console

from mlhs import memory
from mlhs.case import Case
from mlhs.commands import load_commands
from mlhs.ui.repl import Repl
from test_focus import OPEN, with_focus

UPDATE = "<memory>\n## Project\ntimeout 30 (src/App.java:1)\n</memory>"


def test_unchanged_case_costs_no_request(tmp_path):
    notes = str(tmp_path / "notes")
    c = Case("t1", question="q", opened="x")
    c.add_evidence("e1", "s:1")
    asked = []

    async def ask(messages, max_tokens):
        asked.append(1)
        return UPDATE
    assert "updated from task t1" in asyncio.run(memory.distill(notes, c, ask))
    assert asyncio.run(memory.distill(notes, c, ask)) == "" and len(asked) == 1
    c.add_evidence("e2", "s:2")
    asyncio.run(memory.distill(notes, c, ask))
    assert len(asked) == 2
    old = Case("t0", question="q", opened="x", distilled="2026-12-15T10:00:00")      # an earlier version's date
    old.add_evidence("e", "s")
    assert old.up_to_date()


def make_repl(tmp_path, ask):
    agent, _ = with_focus(tmp_path, [])
    agent.ask = ask
    agent.tools.call("case_open", OPEN[1], agent.ctx)
    agent.tools.call("evidence", {"claim": "timeout is 30", "source": "src/App.java:1"}, agent.ctx)
    return agent, Repl(agent, load_commands(), console=Console(record=True, width=200))


def test_quitting_saves_the_current_case_once(tmp_path):
    asked = []

    async def ask(messages, max_tokens):
        asked.append(messages)
        return UPDATE
    agent, repl = make_repl(tmp_path, ask)
    assert asyncio.run(repl.handle("/quit")) is False
    asyncio.run(repl.leave())
    assert len(asked) == 1 and "timeout is 30" in asked[0][1]["content"]
    assert "timeout 30" in open(f"{agent.ctx.areas.notes}/.context/memory.md").read()
    asyncio.run(repl.leave())                                  # nothing new: no request
    assert len(asked) == 1
    asyncio.run(agent.model.close())


def test_ctrl_c_while_saving_quits_without_it(tmp_path):
    async def slow(messages, max_tokens):
        await asyncio.sleep(30)
        return UPDATE
    agent, repl = make_repl(tmp_path, slow)

    async def go():
        leaving = asyncio.ensure_future(repl.leave())
        await asyncio.sleep(0.05)
        repl.saving.cancel()                                   # what the SIGINT handler does
        await asyncio.wait_for(leaving, 2)
    asyncio.run(go())
    assert "quitting without saving the memory" in repl.console.export_text()
    assert not agent.focus.case.up_to_date()                   # still waiting: the next start offers it
    asyncio.run(agent.model.close())


def test_help_describes_quitting(tmp_path):
    agent, repl = make_repl(tmp_path, None)
    repl.help()
    out = repl.console.export_text()
    assert "Ctrl+D, /quit    quit, saving the project memory first" in out
    assert "on an empty line: quit" in out and "again while it saves: quit without it" in out
    asyncio.run(agent.model.close())


def test_task_new_saves_in_the_background_and_quitting_waits_for_it(tmp_path):
    gate = asyncio.Event()

    async def slow(messages, max_tokens):
        await gate.wait()
        return UPDATE
    agent, repl = make_repl(tmp_path, slow)

    async def go():
        await repl.handle("/task new")
        await asyncio.sleep(0.05)
        assert "saving the project memory (task initial)" in repl.toolbar()
        leaving = asyncio.ensure_future(repl.leave())
        await asyncio.sleep(0.05)
        assert not leaving.done()                                # quitting waits for it
        gate.set()
        await asyncio.wait_for(leaving, 2)
    asyncio.run(go())
    assert "timeout 30" in open(f"{agent.ctx.areas.notes}/.context/memory.md").read()
    asyncio.run(agent.model.close())
