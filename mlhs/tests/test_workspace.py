import asyncio
import datetime as dt
import os

import pytest
from rich.console import Console

from mlhs import context
from mlhs.access import Areas
from mlhs.commands import load_commands, parse, split, template
from mlhs.ui.markdown import MarkdownStream
from mlhs.workspace import layout, tasks
from mlhs.workspace.prompts import PromptLog
from mlhs.workspace.text import meaningful

NOW = dt.datetime(2026, 12, 15, 10, 30, 0)


@pytest.fixture
def areas(tmp_path):
    (tmp_path / "p").mkdir()
    return Areas.create(tmp_path / "p", tmp_path / "notes")


def test_template_alone_is_no_task():
    assert meaningful(template("current-task.md")) == ""
    assert meaningful("# Task\n<!-- hint -->\nFix the retry.\n- In scope:\n") == "# Task\n\nFix the retry.\n- In scope:"


def test_new_task_archives_the_task(areas):
    notes = areas.notes
    open(layout.task_path(notes), "w").write("# Task\nold one\n")
    os.makedirs(layout.context_dir(notes))
    open(layout.progress_path(notes), "w").write("progress\n")
    done = tasks.new_task(notes, "# Task\n", NOW)
    assert done["id"] == "2026-12-15_10-30-00"
    assert done["archived"] == os.path.join(notes, "tasks", "initial", "task.md")
    assert open(done["archived"]).read() == "# Task\nold one\n"
    assert done["progress"] == os.path.join(notes, ".context", "archive", "2026-12-15_10-30-00_progress.md")
    assert layout.task_id(notes) == "2026-12-15_10-30-00"
    assert open(os.path.join(notes, ".context/state/tasks.tsv")).read() == "initial\t2026-12-15_10-30-00\n"
    assert open(layout.task_path(notes)).read() == "# Task\n"
    assert os.path.isdir(layout.task_dir(notes, "2026-12-15_10-30-00")) and os.path.isdir(layout.inbox_dir(notes))
    again = tasks.new_task(notes, None, NOW)                    # same second: a suffix
    assert again["id"] == "2026-12-15_10-30-00-1"
    assert again["archived"] == os.path.join(notes, "tasks", "2026-12-15_10-30-00", "task.md")
    assert not os.path.exists(layout.task_path(notes))          # no template: no current task
    assert not os.path.exists(os.path.join(notes, ".context/state/merge.lock"))


def test_new_task_moves_the_inbox(areas):
    notes = areas.notes
    os.makedirs(os.path.join(notes, "inbox", "dumps"))
    open(os.path.join(notes, "inbox", "app.log"), "w").write("hello\n")
    open(os.path.join(notes, "inbox", ".DS_Store"), "w").write("x")
    open(os.path.join(notes, "inbox", "keep.sql"), "w").write("select 1")
    for n in ("a.csv", "b.csv"):
        open(os.path.join(notes, "inbox", "dumps", n), "w").write("1")
    done = tasks.new_task(notes, None, NOW, keep=("keep.sql",))
    assert done["inbox"] == ["app.log", "dumps"]
    assert sorted(os.listdir(os.path.join(notes, "inbox"))) == [".DS_Store", "keep.sql"]
    assert open(os.path.join(notes, "tasks/initial/inbox.md")).read() == (
        "# Inbox of task initial\n\nMoved here from inbox/ on 2026-12-15 10:30:00 (a new task started):\n\n"
        "- app.log — 6 bytes, sha256 5891b5b522d5df08\n- dumps/ — folder, 2 files\n")


def test_new_task_waits_for_the_lock(areas):
    os.makedirs(os.path.join(areas.notes, ".context/state/merge.lock"))
    assert tasks.new_task(areas.notes, None, NOW) is None
    old = os.path.join(areas.notes, ".context/state/merge.lock")
    os.utime(old, (0, 0))                                       # stale: taken over
    assert tasks.new_task(areas.notes, None, NOW) is not None


def test_prompt_log(areas):
    log = PromptLog(areas.notes)
    log.submit("why does it time out?")
    assert open(layout.prompt_path(areas.notes)).read() == "why does it time out?\n"
    log.finish(True)
    assert not os.path.exists(layout.prompt_path(areas.notes))
    archived = os.listdir(layout.archive_dir(areas.notes))
    assert len(archived) == 1 and archived[0].endswith("_prompt.txt")
    open(layout.prompt_path(areas.notes), "w").write("left by a dead process\n")
    log2 = PromptLog(areas.notes)
    log2.submit("next")
    assert any(n.endswith("_prompt_unfinished.txt") for n in os.listdir(layout.archive_dir(areas.notes)))


def test_commands_expand_and_override(tmp_path):
    cmds = load_commands()
    assert set(cmds) >= {"design", "investigate", "review", "document"}
    assert "Extra focus from the user: none." in cmds["design"].expand("")
    assert "Extra focus from the user: the retry policy." in cmds["design"].expand("the retry policy")
    assert cmds["investigate"].expand("").startswith("Investigate: the current task")
    assert "<project_notes>" not in "".join(c.body for c in cmds.values())
    (tmp_path / "design.md").write_text("---\ndescription: mine\n---\nMy design of $@.\n")
    (tmp_path / "Bad Name.md").write_text("x")
    mine = load_commands(tmp_path)
    assert mine["design"].description == "mine" and mine["design"].expand("X") == "My design of X."
    assert "Bad Name" not in mine
    assert split("/design focus on retries") == ("design", "focus on retries")
    assert split("/task") == ("task", "")
    assert split("/etc/hosts: what is it?") is None and split("why?") is None
    assert parse("x", "no front matter $ARGUMENTS").expand("a b") == "no front matter a b"


def test_system_prompt_carries_the_project(areas):
    notes = areas.notes
    os.makedirs(layout.context_dir(notes))
    open(layout.rules_path(notes), "w").write("# Rules\n<!-- hint -->\nUse Java 21.\n")
    open(layout.task_path(notes), "w").write(template("current-task.md"))
    open(os.path.join(areas.project, "AGENTS.md"), "w").write("Run mvn verify before committing.\n")
    text = context.system_prompt(areas)
    assert "Use Java 21." in text and "hint" not in text
    assert "No current task is written down" in text             # the bare template
    assert "Run mvn verify" in text and "doesn't apply to you" in text
    assert f"{notes}/tasks/initial/" in text
    open(layout.task_path(notes), "w").write("# Task\nExplain the retry policy.\n")
    open(layout.progress_path(notes), "w").write("- read RetryConfig\n")
    text = context.system_prompt(areas)
    assert "Explain the retry policy." in text and "read RetryConfig" in text


def test_markdown_streams_whole_blocks():
    console = Console(record=True, width=80, force_terminal=False)
    md = MarkdownStream(console)
    md.feed("# Title\n\nSome **bold")
    assert "Title" in console.export_text(clear=False) and "Some" not in console.export_text(clear=False)
    md.feed("** text.\n\n```python\nx = 1\n\ny = 2\n")
    out = console.export_text(clear=False)
    assert "bold text." in out and "x = 1" not in out           # the fence isn't closed yet
    md.feed("```\n\nDone.")
    md.flush()
    out = console.export_text()
    assert "y = 2" in out and "Done." in out and "**" not in out and "```" not in out


def test_repl_commands(areas):
    from mlhs.agent import Agent
    from mlhs.tools import Context, Registry
    from mlhs.ui.repl import Repl

    agent = Agent(model=None, tools=Registry([]), ctx=Context(areas), system=lambda: "", model_id="m",
                  messages=[{"role": "user", "content": "old"}])
    repl = Repl(agent, load_commands(), console=Console(record=True))
    sent = []

    async def turn(prompt, require=None):
        sent.append(prompt)
    repl.turn = turn
    asyncio.run(repl.handle("/design caching"))
    assert "Extra focus from the user: caching." in sent[0]
    asyncio.run(repl.handle("/etc/hosts: what is it?"))
    assert sent[1] == "/etc/hosts: what is it?"
    asyncio.run(repl.handle("/task new"))
    assert repl.agent.messages == [] and os.path.exists(layout.task_path(areas.notes))
    assert repl.agent.ctx.task_dir.startswith("tasks/")
    assert asyncio.run(repl.handle("/nope")) is True and "unknown command" in repl.console.export_text()
    assert asyncio.run(repl.handle("/quit")) is False


def test_the_prompt_says_where_things_are(areas):
    os.makedirs(os.path.join(areas.project, "be-services"))
    text = context.system_prompt(areas)
    assert "Its top level: be-services/" in text
    assert f"reports of the current task: {areas.notes}/tasks/initial/" in text
    assert "`tasks/initial/<name>.md`" in text and "is a guess: `ls` or `find` first" in text
