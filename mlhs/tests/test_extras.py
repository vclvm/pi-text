"""Typing while the agent works, /thinking, /compact with instructions, skills."""

import asyncio
import json
import os

from prompt_toolkit import PromptSession
from prompt_toolkit.input import create_pipe_input
from prompt_toolkit.output import DummyOutput
from rich.console import Console

from mlhs import compaction, skills
from mlhs.commands import load_commands
from mlhs.tools import Registry, Tool, schema
from mlhs.ui.repl import Repl
from test_agent import Router, make_agent


def bodies(router):
    return [json.dumps(r) for r in router.requests]


def test_a_hint_reaches_the_model_at_its_next_step(tmp_path):
    router = Router([[("hint", {})], "done"])
    agent = make_agent(tmp_path, router)
    agent.tools = Registry([Tool("hint", "test", schema({}), lambda a, c: agent.steer("look at payment-service") or "ok")])
    events = []
    assert asyncio.run(agent.run("go", lambda k, d: events.append(k))) == "done"
    assert "[The user, while you were working:] look at payment-service" in bodies(router)[1]
    assert "steered" in events
    asyncio.run(agent.model.close())


def test_a_hint_during_the_final_answer_keeps_it_going(tmp_path):
    router = Router(["first answer", "second answer"])
    agent = make_agent(tmp_path, router)
    sent = []

    def on(kind, data):
        if kind == "text" and not sent:
            sent.append(1)
            agent.steer("also check the retry")
    assert asyncio.run(agent.run("go", on)) == "second answer"
    assert "also check the retry" in bodies(router)[1]
    asyncio.run(agent.model.close())


def test_thinking_level_goes_with_every_request(tmp_path):
    router = Router(["a", "b"])
    agent = make_agent(tmp_path, router)
    asyncio.run(agent.run("one"))
    assert router.requests[0]["reasoning_effort"] == "high"                # glm*'s default
    assert router.requests[0]["temperature"] == 1.0 and router.requests[0]["top_p"] == 0.95
    agent.thinking = "max"
    asyncio.run(agent.run("two"))
    assert router.requests[1]["reasoning_effort"] == "max"
    asyncio.run(agent.model.close())


def test_compact_with_instructions():
    seen = []

    async def ask(request, max_tokens):
        seen.append(request)
        return "summary"
    msgs = [{"role": "user", "content": "q"}, {"role": "assistant", "content": "a" * 4000},
            {"role": "user", "content": "q2"}, {"role": "assistant", "content": "b"}]
    asyncio.run(compaction.compact(msgs, 2000, ask, instructions="the SQL of Q1"))
    assert seen[0][0]["content"].endswith("keep, above all: the SQL of Q1")


def test_skills_project_wins_and_stays_in_its_folder(tmp_path):
    project, home = tmp_path / "sources" / "skills", tmp_path / "home" / "skills"
    (home / "oml").mkdir(parents=True)
    (home / "oml" / "SKILL.md").write_text("---\nname: oml\ndescription: global one\n---\nglobal\n")
    (project / "oml" / "examples").mkdir(parents=True)
    (project / "oml" / "SKILL.md").write_text("---\nname: oml\ndescription: Reading OutSystems OML exports\n---\n"
                                              "Entities are in <Entity>.\n")
    (project / "oml" / "examples" / "order.xml").write_text("<Entity Name='Order'/>")
    (project / "plsql").mkdir()
    (project / "plsql" / "SKILL.md").write_text("# PL/SQL conventions of the ORD schema\nPKG_ prefix.\n")
    (tmp_path / "secret.txt").write_text("no")
    os.symlink(tmp_path / "secret.txt", project / "oml" / "leak")
    found = skills.discover(str(project), str(home))
    assert found["oml"].description == "Reading OutSystems OML exports" and found["oml"].where == "project"
    assert found["plsql"].description == "PL/SQL conventions of the ORD schema"
    section = skills.prompt_section(found)
    assert "- oml: Reading OutSystems OML exports" in section and "Entities are in" not in section
    tool = Registry([skills.tool(lambda: skills.discover(str(project), str(home)))])
    out = tool.call("skill", {"name": "oml"}, None)
    assert "Entities are in <Entity>." in out and "examples/order.xml" in out and "---" not in out
    assert "<Entity Name='Order'/>" in tool.call("skill", {"name": "oml", "file": "examples/order.xml"}, None)
    assert tool.call("skill", {"name": "oml", "file": "../plsql/SKILL.md"}, None).startswith("Error:")
    assert tool.call("skill", {"name": "oml", "file": "leak"}, None).startswith("Error:")
    assert tool.call("skill", {"name": "nope"}, None).startswith("Error: no skill")


def test_typing_while_the_agent_works(tmp_path):
    import time
    router = Router([[("slow", {})], [("slow", {})], "done"])
    agent = make_agent(tmp_path, router)
    agent.tools = Registry([Tool("slow", "a tool that takes a while", schema({}), lambda a, c: time.sleep(0.3) or "ok")])
    repl = Repl(agent, load_commands(), console=Console(record=True, width=200))

    async def go():
        with create_pipe_input() as inp:
            repl.session = PromptSession(input=inp, output=DummyOutput())
            inp.send_text("not there, look at the timeout\n+/case\n/task new\n")
            await repl.turn("why?")
    asyncio.run(go())
    assert any("look at the timeout" in m.get("content", "") for m in agent.messages if m["role"] == "user")
    assert repl.follow == ["/case"]
    out = repl.console.export_text()
    assert "commands wait for the end of the run" in out and "queued" in out
    assert repl.running is None and repl.typing is None
    asyncio.run(agent.model.close())


def test_thinking_command_and_toolbar(tmp_path):
    agent = make_agent(tmp_path, Router([]))
    repl = Repl(agent, load_commands(), console=Console(record=True, width=200))
    asyncio.run(repl.handle("/thinking high"))
    assert agent.thinking == "high" and "thinking high" in repl.toolbar()
    asyncio.run(repl.handle("/thinking default"))
    assert agent.thinking == "" and "thinking" not in repl.toolbar()
    asyncio.run(repl.handle("/thinking lots"))
    assert "usage: /thinking" in repl.console.export_text()
    asyncio.run(agent.model.close())
