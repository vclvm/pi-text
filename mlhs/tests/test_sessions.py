import asyncio
import json
import os

from prompt_toolkit import PromptSession
from prompt_toolkit.input import create_pipe_input
from prompt_toolkit.output import DummyOutput
from rich.console import Console

from mlhs import compaction, sessions
from mlhs.commands import load_commands
from mlhs.config import ModelInfo
from mlhs.ui.approve import Approver, refuse
from mlhs.ui.repl import Repl
from test_agent import Router, make_agent


def call(id_, name="read", args='{"path": "a"}'):
    return {"id": id_, "type": "function", "function": {"name": name, "arguments": args}}


def run_of(n, big=0):
    """A user request, then n rounds of a tool call and its result."""
    msgs = [{"role": "user", "content": "Explain the retry policy."}]
    for i in range(n):
        msgs.append({"role": "assistant", "content": f"step {i}", "tool_calls": [call(f"c{i}")]})
        msgs.append({"role": "tool", "tool_call_id": f"c{i}", "name": "read", "content": "x" * big})
    return msgs


def test_cut_never_splits_a_call_from_its_result():
    msgs = run_of(10, big=2000)
    starts = compaction.safe_starts(msgs)
    assert all(msgs[i]["role"] != "tool" for i in starts)
    i = compaction.cut_point(msgs, keep_tokens=1500)
    assert msgs[i]["role"] == "assistant" and 0 < i < len(msgs)
    assert compaction.cut_point([{"role": "user", "content": "hi"}], 10) == 0


def test_compaction_keeps_the_request_word_for_word():
    msgs = run_of(10, big=2000)
    seen = []

    async def ask(request, max_tokens):
        seen.append(request)
        return "## Goal\nexplain retries"
    summary, kept = asyncio.run(compaction.compact(msgs, window=4000, ask=ask))
    assert "explain retries" in summary and "Explain the retry policy." in summary.split("word for word")[1]
    assert 0 < kept < len(msgs) and msgs[-kept]["role"] == "assistant"
    assert "[shortened]" in seen[0][1]["content"]                         # tool results cut for the summary


def test_agent_records_the_session_and_compacts_when_near_the_window(tmp_path):
    router = Router([[("read", {"path": "src/App.java"})]] * 6 + ["done"], prompt_tokens=0)
    agent = make_agent(tmp_path, router)
    (tmp_path / "p" / "src" / "App.java").write_text("class App { int timeout = 30; }\n" * 60)
    first = len(json.dumps(agent.tools.specs())) // 4 + 600
    agent.window = first * 2
    agent.max_tokens = 100
    agent.session = sessions.Session(agent.ctx.areas.notes, agent.model_id)
    events = []
    answer = asyncio.run(agent.run("Explain the timeout " + "please " * 20, lambda k, d: events.append(k)))
    assert answer == "done" and "compacted" in events and 1 <= router.summaries <= 2
    assert agent.messages[0]["content"].startswith(sessions.SUMMARY_PREFIX)
    assert "Explain the timeout" in agent.messages[0]["content"]
    meta, loaded, model = sessions.load(agent.session.path)
    assert loaded == agent.messages and model == "glm-test" and meta["task"] == "initial"
    summary_request = [r for r in router.requests if "summarize an agent's conversation" in r["messages"][0]["content"]]
    assert summary_request and "_tool_call id=" not in json.dumps(summary_request[0])   # no tools in it
    asyncio.run(agent.model.close())


def test_a_session_cut_by_a_crash_loads(tmp_path):
    s = sessions.Session(str(tmp_path), "m")
    s.message({"role": "user", "content": "go"})
    s.message({"role": "assistant", "content": "", "tool_calls": [call("c1")]})
    with open(s.path, "a") as f:
        f.write('{"type": "message", "message": {"role": "tool", "tool_c')       # half a line
    meta, msgs, model = sessions.load(s.path)
    assert [m["role"] for m in msgs] == ["user", "assistant", "tool"]
    assert msgs[-1]["content"].startswith("Error: the session ended")
    listed = sessions.listing(str(tmp_path))
    assert listed[0].first == "go" and listed[0].messages == 2


def test_no_file_for_an_empty_session(tmp_path):
    sessions.Session(str(tmp_path), "m")
    assert not os.path.exists(sessions.sessions_dir(str(tmp_path)))


def test_resume_and_model_in_the_repl(tmp_path):
    router = Router(["first answer", "second answer"])
    agent = make_agent(tmp_path, router)
    models = [ModelInfo("glm-test", 200000, 8192), ModelInfo("qwen", 32768, 4096)]
    repl = Repl(agent, load_commands(), console=Console(record=True, width=200), models=models)
    asyncio.run(repl.handle("why?"))
    asyncio.run(repl.handle("/model qwen"))
    assert agent.model_id == "qwen" and agent.window == 32768
    asyncio.run(repl.handle("/new"))
    assert agent.messages == []
    asyncio.run(repl.handle("/resume"))
    out = repl.console.export_text()
    assert "1. " in out and "why?" in out
    asyncio.run(repl.handle("/resume 1"))
    assert [m["content"] for m in agent.messages] == ["why?", "first answer"]
    assert agent.model_id == "qwen"                                   # the session's last model
    assert repl.last == "first answer"
    assert "qwen" in repl.toolbar() and "2 messages" in repl.toolbar()
    asyncio.run(agent.model.close())


def test_approver_asks_and_defaults_to_the_safe_choice():
    choices = [("once", "Allow once"), ("deny", "Deny")]
    assert refuse("fetch?", choices) == "deny"

    async def go(keys):
        with create_pipe_input() as inp:
            inp.send_text(keys)
            approver = Approver(asyncio.get_running_loop(), Console(record=True),
                                PromptSession(input=inp, output=DummyOutput()))
            return await asyncio.to_thread(approver, "Fetch https://x.example?", choices)
    assert asyncio.run(go("7\n1\n")) == "once"             # an invalid answer is asked again
    assert asyncio.run(go("\x04")) == "deny"               # Ctrl+D
