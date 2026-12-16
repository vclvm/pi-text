"""The agent loop end to end through the real bridge (bridge.py) against a fake router."""

import asyncio
import json
import re

import httpx
import pytest

from mlhs.access import Areas
from mlhs.agent import Agent
from mlhs.config import Config, ModelInfo
from mlhs.model import Model, bridge_module
from mlhs.tools import Context, Registry, fs, notes

BRIDGE = {"UPSTREAM_STREAM": "false", "FINISH_CHECK": "off", "MIN_REQUEST_INTERVAL": "0", "TRACE": "",
          "RECOVER": "false", "KEEP_THINKING": "off"}


class Router:
    """Answers each request with the next scripted reply; a reply may call tools by name."""

    def __init__(self, replies, prompt_tokens=100):
        self.replies = list(replies)
        self.requests = []
        self.prompt_tokens = prompt_tokens       # 0: counted from the request's size
        self.summaries = 0
        self.special: list = []                  # (marker in a request without tools, reply or replies)

    def __call__(self, request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        self.requests.append(body)
        text = "\n".join(m["content"] for m in body["messages"])
        nonce = re.search(r'<([a-z_]+) id="([0-9a-f]{16})"', text)       # the protocol's tag and nonce
        special = next((r for marker, r in self.special if marker in text), None) if nonce is None else None
        if nonce is None and "summarize an agent's conversation" in text:   # a compaction: no tools
            self.summaries += 1
            reply = "## Goal\nsummary text"
        elif special is not None:                                         # e.g. the critic
            reply = special.pop(0) if isinstance(special, list) else special
        else:
            reply = self.replies.pop(0)
        if isinstance(reply, list):     # tool calls
            reply = "\n".join(
                f'<{nonce.group(1)} id="{nonce.group(2)}">\n{json.dumps({"name": n, "arguments": a})}\n</{nonce.group(1)}>'
                for n, a in reply)
        return httpx.Response(200, json={
            "id": "x", "object": "chat.completion", "model": body["model"],
            "choices": [{"index": 0, "message": {"role": "assistant", "content": reply}, "finish_reason": "stop"}],
            "usage": {"prompt_tokens": self.prompt_tokens or len(request.content) // 4, "completion_tokens": 10}})


def make_agent(tmp_path, router):
    project = tmp_path / "p"
    (project / "src").mkdir(parents=True)
    (project / "src" / "App.java").write_text("class App { int timeout = 30; }\n")
    areas = Areas.create(project, tmp_path / "notes")
    cfg = Config(url="http://router.test/v1", key="k", models=[ModelInfo("glm-test", 200000, 8192)],
                 bridge=dict(BRIDGE))
    model = Model(cfg, transport=httpx.MockTransport(router))
    return Agent(model=model, tools=Registry(fs.tools() + notes.tools()), ctx=Context(areas),
                 system=lambda: "You are a test.", model_id="glm-test", max_tokens=8192)


def test_loop_runs_tools_and_answers(tmp_path):
    router = Router([
        [("grep", {"pattern": "timeout"}), ("read", {"path": "src/App.java"})],
        [("write", {"path": "tasks/initial/answer.md", "content": "timeout is 30\n"})],
        "The timeout is 30 (src/App.java:1).",
    ])
    agent = make_agent(tmp_path, router)
    events = []
    answer = asyncio.run(agent.run("What is the timeout?", lambda k, d: events.append((k, d))))
    assert answer == "The timeout is 30 (src/App.java:1)."
    kinds = [k for k, _ in events]
    assert kinds.count("tool_start") == 3 and kinds[-1] == "turn_end"
    results = [d["result"] for k, d in events if k == "tool_end"]
    assert results[0].startswith("src/App.java:1:") and "int timeout" in results[1]
    assert (tmp_path / "notes" / "tasks" / "initial" / "answer.md").read_text() == "timeout is 30\n"
    # the second request carried the tool results back, as the bridge renders them
    second = "\n".join(m["content"] for m in router.requests[1]["messages"])
    assert '<tool_result name="grep"' in second and "int timeout" in second
    assert router.requests[0]["model"] == "glm-test" and agent.usage.completion == 30
    asyncio.run(agent.model.close())


def test_refused_paths_reach_the_model_as_errors(tmp_path):
    router = Router([[("read", {"path": "/etc/passwd"}), ("write", {"path": "../p/src/App.java", "content": "x"})],
                     "Can't."])
    agent = make_agent(tmp_path, router)
    events = []
    asyncio.run(agent.run("go", lambda k, d: events.append((k, d))))
    results = [d["result"] for k, d in events if k == "tool_end"]
    assert all(r.startswith("Error:") for r in results)
    assert (tmp_path / "p" / "src" / "App.java").read_text().startswith("class App")
    asyncio.run(agent.model.close())


def test_interrupted_run_leaves_a_consistent_history(tmp_path):
    router = Router([[("read", {"path": "src/App.java"})], "ok"])
    agent = make_agent(tmp_path, router)

    async def go():
        task = asyncio.ensure_future(agent.run("go", lambda k, d: task.cancel() if k == "tool_start" else None))
        with pytest.raises(asyncio.CancelledError):
            await task
    asyncio.run(go())
    calls = [c["id"] for m in agent.messages if m["role"] == "assistant" for c in m.get("tool_calls", [])]
    answered = [m["tool_call_id"] for m in agent.messages if m["role"] == "tool"]
    assert calls and calls == answered
    asyncio.run(agent.model.close())


def test_the_bridge_is_imported_unchanged():
    b = bridge_module()
    assert hasattr(b, "prepare_request") and hasattr(b.Bridge, "run") and hasattr(b.Settings, "from_env")
