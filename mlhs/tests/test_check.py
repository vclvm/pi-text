import asyncio
import os

from mlhs import check
from mlhs.focus import Focus
from mlhs.tools import Registry, case as case_tools
from test_agent import Router, make_agent
from test_focus import OPEN
from test_git import make_repo


def test_citations(tmp_path):
    repo = make_repo(tmp_path / "p")
    notes = tmp_path / "notes"
    (notes / "inbox").mkdir(parents=True)
    (notes / "inbox" / "app.log").write_text("a\nb\nc\n")
    files = check.Files(str(repo), str(notes))
    good = ("The retry is set in `src/Retry.java:2` (and Retry.java:1-3); the log shows it at inbox/app.log:3; "
            "on the branch it is `src/Retry.java:3 @ feature/abc-123-longer-retry`; see https://x.example/a.html:8")
    assert check.citation_problems(good, files) == []
    bad = "In src/Retry.java:40, in src/Gone.java:1, in Retry.java:9-2, in src/New.java:1 @ main, src/Retry.java:9 @ nope"
    found = check.citation_problems(bad, files)
    assert any("has only 3 lines" in p for p in found)
    assert any("no file src/Gone.java" in p for p in found)
    assert any("isn't in revision main" in p for p in found)              # New.java exists only on the branch
    assert any("@ nope" in p for p in found)


def test_jira_keys_must_have_been_read():
    assert check.key_problems("ABC-1 and ABC-2 and DEF-3", {"ABC-1"}, "task: see DEF-3") == [
        "ABC-2 is named but was never read in this case (jira_issue/jira_related), nor named by the task: "
        "read it, or don't rely on it"]


def run_case(tmp_path, replies, critic_replies):
    router = Router(replies)
    router.special = [("You check one thing", critic_replies)]
    agent = make_agent(tmp_path, router)
    agent.focus = Focus(agent.ctx.areas.notes, project=agent.ctx.areas.project)
    agent.ctx.extra["focus"] = agent.focus
    agent.tools = Registry(list(agent.tools.tools.values()) + case_tools.tools())
    events = []
    answer = asyncio.run(agent.run("go", lambda k, d: events.append((k, d))))
    asyncio.run(agent.model.close())
    return agent, router, events, answer


REPORT = "tasks/initial/2026-12-16_10-00-00_timeout_investigation.md"


def test_report_is_checked_fixed_then_criticized(tmp_path):
    agent, router, events, answer = run_case(tmp_path, [
        [OPEN],
        [("evidence", {"claim": "timeout is 30", "source": "src/App.java:1", "hypothesis": "H1"}),
         ("write", {"path": REPORT, "content": "# Timeout\nIt is 30 (src/App.java:7).\n"})],
        "Done: the timeout is 30.",                                           # the check finds :7
        [("write", {"path": REPORT, "content": "# Timeout\nIt is 30 (src/App.java:1).\n"})],
        "Done again.",                                                        # check passes, critic: partly
        [("edit", {"path": REPORT, "old_text": "It is 30", "new_text": "It is 30; the default lives there"})],
        "Final.",
    ], ["VERDICT: partly\nMISSING: why it fires\nUNSUPPORTED: nothing"])
    assert answer == "Final."
    msgs = [m["content"] for m in agent.messages if m["role"] == "user"]
    assert any(m.startswith("[mlhs check]") and "src/App.java:7" in m and "has only 1 lines" in m for m in msgs)
    assert any(m.startswith("[mlhs critic]") and "why it fires" in m for m in msgs)
    assert sum(1 for k, d in events if k == "critic" and d["verdict"] == "partly") == 1   # once per run
    c = agent.focus.case
    assert c.critic[-1]["verdict"] == "partly"
    assert "**Critic" in open(os.path.join(agent.ctx.areas.notes, "tasks/initial/case.md")).read()


def test_no_report_no_check(tmp_path):
    agent, router, events, answer = run_case(tmp_path, [[OPEN], "It is 30."], ["VERDICT: answers"])
    assert answer == "It is 30." and not any(k in ("check", "critic") for k, _ in events)


def test_the_check_gives_up_after_two_rounds(tmp_path):
    bad = [("write", {"path": REPORT, "content": "see src/Nope.java:1"})]
    agent, router, events, answer = run_case(tmp_path, [[OPEN], bad, "a", bad, "b", "c"],
                                             ["VERDICT: answers\nMISSING: nothing"])
    assert answer == "c"
    assert sum(1 for k, d in events if k == "check" and d["problems"]) == 2
    assert any(k == "critic" and d["verdict"] == "answers" for k, d in events)
