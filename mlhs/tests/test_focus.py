"""The case file and the focus machinery: pinned block, forced opening, checkpoints, budget,
distilling into the memory, the inbox's life."""

import asyncio
import hashlib
import json
import os

import pytest
from rich.console import Console

from mlhs import memory
from mlhs.case import Case
from mlhs.commands import load_commands
from mlhs.focus import Focus
from mlhs.tools import Registry, case as case_tools
from mlhs.ui.repl import Repl
from mlhs.workspace import inbox, layout, tasks
from test_agent import Router, make_agent


def with_focus(tmp_path, replies, budget=80, checkpoint=8, ask=None):
    router = Router(replies)
    agent = make_agent(tmp_path, router)
    agent.focus = Focus(agent.ctx.areas.notes, budget, checkpoint, ask)
    agent.ctx.extra["focus"] = agent.focus
    agent.tools = Registry(list(agent.tools.tools.values()) + case_tools.tools())
    return agent, router


OPEN = ("case_open", {"question": "Why does the timeout fire?", "done_when": "the cause with evidence",
                      "scope_in": ["api"], "hypotheses": ["the default is too low"]})


def text_of(request):
    return "\n".join(m["content"] for m in request["messages"])


def test_investigation_must_open_the_case_first_and_the_case_is_pinned(tmp_path):
    agent, router = with_focus(tmp_path, [
        [OPEN],
        [("read", {"path": "src/App.java"}), ("evidence", {"claim": "timeout is 30", "source": "src/App.java:1", "hypothesis": "H1"})],
        "The timeout is 30.",
    ])
    answer = asyncio.run(agent.run("/investigate the timeout", require="case_open"))
    assert answer == "The timeout is 30."
    first = text_of(router.requests[0])
    assert '"name": "case_open"' in first and '"name": "read"' not in first          # only case_open offered
    second = router.requests[1]["messages"]
    last = second[-1]["content"]          # the bridge merges it with the tool results, its tool list follows
    assert "<case>\nQuestion: Why does the timeout fire?" in last and last.index("<case>") > last.index("<tool_result")
    assert all("<case>" not in (m.get("content") or "") for m in agent.messages)        # never stored
    c = agent.focus.case
    assert c.calls == 1 and c.since_progress == 0 and c.evidence[0]["source"] == "src/App.java:1"
    md = open(os.path.join(agent.ctx.areas.notes, "tasks/initial/case.md")).read()
    assert "**H1** [open] the default is too low" in md and "**E1** (H1) timeout is 30" in md
    # the next run doesn't force it again: the case is open
    router.replies += ["ok"]
    asyncio.run(agent.run("and the retry?", require="case_open"))
    assert '"name": "read"' in text_of(router.requests[-1])
    asyncio.run(agent.model.close())


def test_hypothesis_needs_evidence_to_be_confirmed(tmp_path):
    agent, _ = with_focus(tmp_path, [])
    ctx, reg = agent.ctx, agent.tools
    reg.call("case_open", OPEN[1], ctx)
    assert "no evidence yet" in reg.call("hypothesis", {"id": "H1", "status": "confirmed"}, ctx)
    reg.call("evidence", {"claim": "x", "source": "a:1", "hypothesis": "H1"}, ctx)
    assert "did you look" in reg.call("hypothesis", {"id": "H1", "status": "confirmed"}, ctx)
    assert reg.call("evidence", {"claim": "x"}, ctx).startswith("Error:")
    linked_later = reg.call("evidence", {"claim": "x", "source": "s", "hypothesis": "H9"}, ctx)
    assert linked_later.startswith("E2 recorded.") and "H9 doesn't exist (yet: H1)" in linked_later
    assert reg.call("hypothesis", {"id": "H7", "text": "a new one", "status": "testing"}, ctx).startswith("H2 [testing]")
    assert "Parked" in reg.call("park", {"question": "why does reporting read ORDERS?"}, ctx)
    assert "nobody can run it" in reg.call("request_data", {"sql": "select 1 from dual", "why": "w"}, ctx)
    asyncio.run(agent.model.close())


def test_checkpoint_then_headless_wrap_up(tmp_path):
    reads = [[("read", {"path": "src/App.java"})]] * 17
    agent, router = with_focus(tmp_path, [[OPEN], *reads, "report written"], checkpoint=4)
    events = []
    asyncio.run(agent.run("go", lambda k, d: events.append((k, d))))
    pinned = [r["messages"][-1]["content"] for r in router.requests]
    pinned = [p[p.find("<case>"):] for p in pinned]
    assert any("CHECKPOINT: 4 tool calls without new evidence" in p for p in pinned)
    said = [d["text"] for k, d in events if k == "focus"]
    assert said and "Stop exploring and write the report" in said[0]
    assert any(m["content"] == said[0] for m in agent.messages if m["role"] == "user")   # stored: it's a decision
    assert any("BUDGET IS USED UP" in p for p in pinned[-3:])                            # wrap-up counts as the budget
    asyncio.run(agent.model.close())


def test_the_user_stops_at_a_checkpoint(tmp_path):
    asked = []

    async def ask(question, choices):
        asked.append(question)
        return "stop"
    reads = [[("read", {"path": "src/App.java"})]] * 10
    agent, _ = with_focus(tmp_path, [[OPEN], *reads, "never"], checkpoint=3, ask=ask)
    answer = asyncio.run(agent.run("go"))
    assert answer == "Stopped by the user at a checkpoint." and "without new evidence" in asked[0]
    asyncio.run(agent.model.close())


def test_budget_more_and_hard_stop(tmp_path):
    asked = []

    async def ask(question, choices):
        asked.append(question)
        return "more" if len(asked) == 1 else "wrap"          # more once, then the report
    reads = [[("read", {"path": "src/App.java"}), ("evidence", {"claim": "c", "source": "s"})]] * 80
    agent, router = with_focus(tmp_path, [[OPEN], *reads], budget=5, ask=ask)
    import mlhs.focus as f
    f.MORE, f.HARD_OVER = 3, 4
    try:
        answer = asyncio.run(agent.run("go"))
    finally:
        f.MORE, f.HARD_OVER = 40, 20
    assert len(asked) == 2 and "used its budget of 5" in asked[0] and "of 8" in asked[1]
    assert answer.startswith("Stopped:") and agent.focus.case.calls == 8 + 4      # the model ignored "report now"
    assert any("asks for the report now" in m["content"] for m in agent.messages if m["role"] == "user")
    asyncio.run(agent.model.close())


def test_distill_writes_the_memory(tmp_path):
    notes = str(tmp_path / "notes")
    c = Case("t1", question="Why stuck orders?", opened="2026-12-15T10:00:00")
    c.hypothesis("callback lost on retry", "confirmed", "a log line of the callback")
    c.add_evidence("retry drops the callback", "payment-service/Retry.java:88", "H1")
    c.queries.append({"id": "Q1", "sql": "select count(*) from orders where status='PENDING'", "why": "how many",
                      "at": "", "status": "answered", "file": "q1.csv"})
    c.save(notes)
    seen = []

    async def ask(messages, max_tokens):
        seen.append(messages)
        return ('<memory>\n## Project\norders\n## Pitfalls\n- retry drops callbacks (payment-service/Retry.java:88)\n</memory>\n'
                '<topic name="payments">\nretry details, 2026-12-15\n</topic>')
    said = asyncio.run(memory.distill(notes, c, ask))
    assert "updated from task t1" in said
    assert "callback lost on retry" in seen[0][1]["content"] and "select count(*)" in seen[0][1]["content"]
    text = open(layout.memory_path(notes)).read()
    state = json.load(open(os.path.join(notes, ".context/state/state.json")))
    assert state["memorySha"] == hashlib.sha256(text.encode()).hexdigest()               # not taken for a hand edit
    assert state["updatedAt"].endswith("Z") and len(state["updatedAt"]) == 24
    assert open(os.path.join(notes, ".context/memory/payments.md")).read() == "retry details, 2026-12-15\n"
    assert Case.load(notes, "t1").distilled and memory.pending(notes) == []
    assert "retry drops callbacks" in memory.memory_block(notes)


def test_distill_waits_for_the_lock_and_stays_pending(tmp_path):
    notes = str(tmp_path / "notes")
    c = Case("t1", question="q", opened="x")
    c.add_evidence("e", "s")
    c.save(notes)
    os.makedirs(os.path.join(notes, ".context/state/merge.lock"))

    async def ask(messages, max_tokens):
        return "<memory>\nm\n</memory>"
    assert "holds the lock" in asyncio.run(memory.distill(notes, c, ask))
    assert [x.task for x in memory.pending(notes)] == ["t1"]

    async def garbage(messages, max_tokens):
        return "sure!"
    os.rmdir(os.path.join(notes, ".context/state/merge.lock"))
    assert "wasn't an update" in asyncio.run(memory.distill(notes, c, garbage))
    assert not os.path.exists(layout.memory_path(notes))


def test_task_new_in_the_repl_archives_inbox_records_queries_and_distills(tmp_path):
    agent, router = with_focus(tmp_path, [])
    notes = agent.ctx.areas.notes
    reg, ctx = agent.tools, agent.ctx
    reg.call("case_open", OPEN[1], ctx)
    reg.call("evidence", {"claim": "timeout is 30", "source": "src/App.java:1", "hypothesis": "H1"}, ctx)
    agent.focus.case.queries.append({"id": "Q1", "sql": "select 1\nfrom dual", "why": "check", "at": "",
                                     "status": "answered", "file": "q1.csv"})
    os.makedirs(layout.inbox_dir(notes), exist_ok=True)
    open(os.path.join(layout.inbox_dir(notes), "q1.csv"), "w").write("1\n")
    asked = []

    async def ask(messages, max_tokens):
        asked.append(messages)
        return "<memory>\n## Project\ntimeout 30 (src/App.java:1)\n</memory>"
    agent.ask = ask
    repl = Repl(agent, load_commands(), console=Console(record=True, width=200))
    async def go():
        await repl.handle("/task new")
        assert repl.background is not None and not repl.background.done()      # the prompt is back at once
        await repl.background
    asyncio.run(go())
    out = repl.console.export_text()
    assert "inbox/ (1 files) moved" in out and "updated from task initial" in out
    listing = open(os.path.join(notes, "tasks/initial/inbox.md")).read()
    assert "- q1.csv — 2 bytes" in listing and "## Queries asked of the user" in listing and "  from dual" in listing
    assert os.path.exists(os.path.join(notes, "tasks/initial/inbox/q1.csv"))
    assert agent.focus.case.task != "initial" and not agent.focus.case.opened              # a fresh case
    asyncio.run(agent.model.close())


def test_inbox_listing_and_cleaning_only_when_confirmed(tmp_path):
    agent, _ = with_focus(tmp_path, [])
    notes = agent.ctx.areas.notes
    for task in ("t1", "t2"):
        os.makedirs(os.path.join(notes, "tasks", task, "inbox"))
        open(os.path.join(notes, "tasks", task, "inbox", "app.log"), "w").write("x" * 2048)
        open(os.path.join(notes, "tasks", task, "inbox.md"), "w").write("list")
    answers = []

    class Approve:
        async def ask(self, question, choices):
            answers.append(question)
            return answers_to.pop(0)
    agent.ctx.extra["approve"] = Approve()
    repl = Repl(agent, load_commands(), console=Console(record=True, width=200))
    asyncio.run(repl.handle("/inbox"))
    assert "t1     2.0 KB  1 files" in repl.console.export_text(clear=False)
    answers_to = ["no"]
    asyncio.run(repl.handle("/inbox clean all"))
    assert os.path.exists(os.path.join(notes, "tasks/t1/inbox/app.log"))
    answers_to = ["yes"]
    asyncio.run(repl.handle("/inbox clean t1"))
    assert not os.path.exists(os.path.join(notes, "tasks/t1/inbox"))
    assert os.path.exists(os.path.join(notes, "tasks/t1/inbox.md")) and os.path.exists(os.path.join(notes, "tasks/t2/inbox"))
    assert "deleted, 2.0 KB freed" in repl.console.export_text()
    assert isinstance(inbox.select(inbox.archived(notes), "older x"), str)
    asyncio.run(agent.model.close())
