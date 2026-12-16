"""The interactive mode: a plain line-based REPL. No full-screen UI, no mouse capture: the terminal's
own selection, copy and scrollback keep working.

Enter sends, Esc then Enter (or Alt+Enter) starts a new line, Tab completes commands.
Ctrl+C: while the agent works, stops it; at the prompt, clears what is typed, or on an empty line
quits; quitting (also /quit, Ctrl+D) first saves the project memory (the current task's case, and
finished ones not saved yet), and a Ctrl+C during that quits at once without it.

While the agent works, the prompt stays (» instead of ›): a line typed there reaches the agent
after its current step (a hint: "not there, look at payment-service"); a line starting with + waits
for the end of the run and then goes as the next message (or command). The agent's output appears
above the line being typed (patch_stdout).
"""

from __future__ import annotations

import asyncio
import base64
import time
import os
import re
import shutil
import signal
import subprocess
import sys
from dataclasses import dataclass, field
from typing import Any

from prompt_toolkit import PromptSession
from prompt_toolkit.completion import Completer, Completion
from prompt_toolkit.history import FileHistory
from prompt_toolkit.key_binding import KeyBindings
from prompt_toolkit.patch_stdout import patch_stdout
from rich.console import Console

from .. import compaction, memory, sessions
from ..agent import Agent, clean
from ..commands import Command, split, template
from ..model import ModelError
from ..workspace import inbox, layout, tasks
from ..workspace.prompts import PromptLog
from .markdown import MarkdownStream  # noqa: F401  (the answer)
from .theme import theme, toolbar_style

BUILTIN = {
    "help": "this list",
    "task": "status | new [--keep file…]: archive the task and its inbox/, start a new one (and a new conversation)",
    "inbox": "what inbox/ and the finished tasks' files take | clean <task id>|older <days>|all",
    "new": "a new conversation (the task and the notes stay)",
    "resume": "[n]: list this project's conversations, or continue number n",
    "model": "[id]: list the models, or switch to one",
    "compact": "[what to keep]: summarize the conversation so far to free the context",
    "thinking": "[low|medium|high|max|default]: how much the model thinks before it answers",
    "case": "the current task's case file: question, hypotheses, evidence, parked questions",
    "thoughts": "the model's thinking of the current (or the last) step, also while it works",
    "memory": "status | distill: put finished tasks' findings into the project memory now",
    "copy": "copy the last answer to the clipboard",
    "quit": "quit, saving the project memory first (also Ctrl+D, or Ctrl+C on an empty line)",
}
TASK_ARGS = ("status", "new", "new --keep ")
MEMORY_ARGS = ("status", "distill")
THINKING = ("low", "medium", "high", "max", "default")
COMMAND = re.compile(r"^/[a-z][a-z-]*(\s|$)")
INBOX_ARGS = ("clean ", "clean older ", "clean all")


def copy_to_clipboard(text: str) -> str:
    for cmd in (["pbcopy"], ["wl-copy"], ["xclip", "-selection", "clipboard"]):
        if shutil.which(cmd[0]):
            subprocess.run(cmd, input=text, text=True, check=False)
            return f"copied {len(text)} characters"
    # OSC 52: the terminal puts it into the clipboard (also over ssh)
    sys.stdout.write("\x1b]52;c;" + base64.b64encode(text.encode()).decode() + "\x07")
    sys.stdout.flush()
    return f"sent {len(text)} characters to the terminal's clipboard (OSC 52)"


GUTTER = "│ "


class Renderer:
    """What the agent does, kept apart from what it answers:

      ── mlhs ─────────────            a turn begins
      │ Reading the retry config.      what it says while it works (text of a step with tool calls)
      │ → read src/Retry.java          a tool call
      │   ✓ src/Retry.java: lines …    its result, one line
      │ ◆ checkpoint: …                the harness's own notes (checks, critic, hints given)

      The answer, as Markdown           the text of the last step (no tool calls), without the gutter

    A step's text is held until the step ends: then it is clear whether it was talk on the way (it
    goes into the gutter) or the answer. What the model does right now is in the status bar
    (status()): how long it has been thinking, how much, the last words of it, and how long nothing
    came; the transcript keeps one line per step's thinking, and /thoughts shows it all.
    """

    QUIET = 15            # seconds without anything from the model before the status bar says so

    def __init__(self, console: Console):
        self.c = console
        self.step: list[str] = []
        self.state = ""
        self.thoughts: list[str] = []
        self.thinking_since: float | None = None
        self.last_thoughts = ""
        self.last_event = time.monotonic()

    def thoughts_now(self) -> str:
        return "".join(self.thoughts) if self.thoughts else self.last_thoughts

    def _end_thinking(self) -> None:
        if not self.thoughts:
            return
        text = "".join(self.thoughts)
        took = time.monotonic() - (self.thinking_since or time.monotonic())
        self.last_thoughts, self.thoughts, self.thinking_since = text, [], None
        self._gutter(f"(thought {_duration(took)}, {_size(len(text))}: /thoughts shows it)")

    def status(self) -> tuple[str, str]:
        """(what the model does now, the last words of its thinking or "")."""
        now = time.monotonic()
        tail = ""
        if self.thoughts:
            text = "".join(self.thoughts)
            line = f"thinking {_duration(now - (self.thinking_since or now))}, {_size(len(text))}"
            tail = " ".join(text[-2000:].split())
        elif self.state == "writing":
            line = f"writing, {_size(len(''.join(self.step)))}"
        else:
            line = self.state or "working"
        quiet = now - self.last_event
        if quiet > self.QUIET:
            line += f" · nothing from the model for {_duration(quiet)}"
        return line, tail

    def begin(self) -> None:
        self.c.print()
        self.c.print("── mlhs " + "─" * max(0, min(self.c.width, 100) - 8), highlight=False, soft_wrap=True)
        self.step, self.state = [], "waiting for the model"
        self.thoughts, self.thinking_since, self.last_event = [], None, time.monotonic()

    def _gutter(self, text: str) -> None:
        for line in text.splitlines() or [""]:
            self.c.print(f"[note]{GUTTER}{_esc(line)}[/note]", highlight=False, soft_wrap=False)

    def _talk(self) -> None:
        """The step's text so far was talk on the way: into the gutter."""
        self._end_thinking()
        text = clean("".join(self.step))
        self.step = []
        if text:
            self._gutter(text)

    def end_text(self) -> None:
        """The run ends here: what the step said is the answer."""
        self._end_thinking()
        text = clean("".join(self.step))
        self.step, self.state = [], ""
        if text:
            self.c.print()
            md = MarkdownStream(self.c)
            md.feed(text + "\n")
            md.flush()

    def __call__(self, kind: str, data: Any) -> None:
        self.last_event = time.monotonic()
        if kind == "text":
            self._end_thinking()
            self.step.append(data)
            self.state = "writing"
        elif kind == "reasoning":
            if self.thinking_since is None:
                self.thinking_since = time.monotonic()
            self.thoughts.append(data)
            self.state = "thinking"
        elif kind == "tool_start":
            self._talk()
            self.state = f"running {data['name']}"
            self.c.print(f"[tool]{GUTTER}→ {_esc(data['summary'])}[/tool]", highlight=False)
        elif kind == "tool_end":
            self.state = "waiting for the model"
            result = data["result"]
            first = (result.splitlines() or [""])[0]
            if result.startswith("Error:"):
                self.c.print(f"[err]{GUTTER}  ✗ {_esc(first[:200])}[/err]", highlight=False)
            else:
                more = result.count("\n")
                self.c.print(f"[note]{GUTTER}  ✓ {_esc(first[:120])}{f' (+{more} lines)' if more else ''}[/note]",
                             highlight=False)
        elif kind == "compacting":
            self._talk()
            self.state = "compacting"
            self._gutter(f"◆ compacting: the model summarizes {data['messages']} messages…")
        elif kind == "compacted":
            self._gutter(f"◆ compacted: {data['messages']} messages summarized, {data['kept']} kept")
        elif kind == "steered":
            self._talk()
            self._gutter(f"↳ given to the agent: {data['text'][:200]}")
        elif kind == "check":
            self._talk()
            found = data["problems"]
            self._gutter(f"◆ check of the report: {'every citation verified' if not found else str(len(found)) + ' to fix'}")
        elif kind == "critic":
            self._talk()
            if data["verdict"] == "…":
                self.state = "the critic reads the report"
            else:
                self._gutter(f"◆ critic: {data['verdict']}" + (f" — {data['notes'][:300]}" if data["verdict"] != "answers" else ""))
        elif kind == "focus":
            self._talk()
            self._gutter(f"◆ {data['text']}")
        elif kind == "turn_end":
            self.end_text()


THOUGHT_LINES = 3


def thought_lines(text: str, lines: int = THOUGHT_LINES) -> list[str]:
    """The end of the model's thinking, as the last `lines` lines that fit the terminal's width."""
    import shutil
    import textwrap
    width = max(30, shutil.get_terminal_size((100, 24)).columns - 4)
    wrapped = textwrap.wrap(text, width=width) or [""]
    shown = wrapped[-lines:]
    return [("  …" if i == 0 and len(wrapped) > lines else "   ") + line for i, line in enumerate(shown)]


def _duration(seconds: float) -> str:
    seconds = int(seconds)
    return f"{seconds // 60}m{seconds % 60:02d}s" if seconds >= 60 else f"{seconds}s"


def _size(chars: int) -> str:
    return f"{chars / 1000:.1f}k characters" if chars >= 1000 else f"{chars} characters"


def _esc(text: str) -> str:
    return text.replace("[", r"\[")


class Commands(Completer):
    def __init__(self, prompts: dict[str, Command], models: list[str] | None = None):
        self.prompts = prompts
        self.models = models or []

    def get_completions(self, document, complete_event):
        text = document.text_before_cursor
        if not text.startswith("/") or "\n" in text:
            return
        if " " in text:
            name, _, arg = text[1:].partition(" ")
            for a in (TASK_ARGS if name == "task" else self.models if name == "model"
                      else INBOX_ARGS if name == "inbox" else MEMORY_ARGS if name == "memory"
                      else THINKING if name == "thinking" else ()):
                if a.startswith(arg):
                    yield Completion(a, start_position=-len(arg))
            return
        for name, desc in [*BUILTIN.items(), *((n, c.description) for n, c in self.prompts.items())]:
            if name.startswith(text[1:]):
                yield Completion(f"/{name}", start_position=-len(text), display_meta=desc[:60])


@dataclass
class Repl:
    agent: Agent
    prompts: dict[str, Command]
    console: Console = field(default_factory=lambda: Console(highlight=False, theme=theme()))
    last: str = ""
    models: list = field(default_factory=list)       # config.ModelInfo

    def __post_init__(self):
        from .theme import ensure
        ensure(self.console)
        self.session: PromptSession | None = None       # set by run(): typing while the agent works
        self.running: asyncio.Task | None = None
        self.typing: asyncio.Task | None = None
        self.follow: list[str] = []
        self.saving: asyncio.Task | None = None
        self.background: asyncio.Task | None = None       # a memory update running while the user goes on
        self.saving_task, self.saving_since = "", 0.0
        self.notes = self.agent.ctx.areas.notes
        self.log = PromptLog(self.notes)
        self.render = Renderer(self.console)
        self.listed: list[sessions.Listed] = []
        if self.agent.session is None:
            self.agent.session = sessions.Session(self.notes, self.agent.model_id)

    def toolbar(self) -> str:
        """Two lines under the input: where things stand, and what the keys do now."""
        a = self.agent
        used = a.usage.last_prompt or compaction.estimate(a.messages)
        pct = int(100 * used / a.window) if a.window else 0
        thinking = f" · thinking {a.thinking}" if a.thinking else ""
        parts = [f"{a.model_id}{thinking}", f"context {pct}%", f"task {layout.task_id(self.notes)}"]
        case = a.focus.case if a.focus is not None else None
        if case is not None and case.opened:
            limit = a.focus.limit()
            parts.append(f"case {case.calls}/{limit} calls, {case.since_progress} since new evidence, "
                         f"{len(case.evidence)} evidence")
        working = self.running is not None and not self.running.done()
        if working:
            queued = f" · {len(self.follow)} queued" if self.follow else ""
            now, tail = self.render.status()
            first = f" ▶ {now} · " + " · ".join(parts) + " "
            keys = f" Enter: a hint for its next step · +text: after the run{queued} · /thoughts · Ctrl+C: stop "
            if tail:
                return first + "\n" + "\n".join(thought_lines(tail)) + "\n" + keys
        else:
            first = " " + " · ".join(parts) + f" · {len(a.messages)} messages "
            keys = " /help · Esc, Enter: new line · Ctrl+C on an empty line: quit "
        if self.saving_task:
            first += f"\n ◆ saving the project memory (task {self.saving_task}), "\
                     f"{_duration(time.monotonic() - self.saving_since)} "
        return first + "\n" + keys

    # ------------------------------------------------------------------ typing while the agent works

    async def _typing_loop(self, run: asyncio.Task) -> None:
        while not run.done():
            try:
                line = await self.session.prompt_async("» ")
            except KeyboardInterrupt:
                run.cancel()
                return
            except EOFError:
                return
            text = line.strip()
            if not text:
                continue
            if text.startswith("+"):
                self.follow.append(text[1:].strip())
                self.say("queued: it goes after this run")
            elif text == "/case":
                self.show_case()
            elif text == "/thoughts":
                self.show_thoughts()
            elif COMMAND.match(text):
                self.say("commands wait for the end of the run (+/command queues one); /case and /thoughts work now", "warn")
            elif run.done():                    # it finished meanwhile: the next message
                self.follow.append(text)
            else:
                self.agent.steer(text)
                self.say("noted: it reaches the agent after its current step")

    def _exit_prompt(self) -> None:
        app = self.session.app if self.session is not None else None
        if app is not None and app.is_running and not (app.future is not None and app.future.done()):
            try:
                app.exit(exception=EOFError())
            except Exception:      # it ended meanwhile
                pass

    def start_typing(self) -> None:
        if self.session is not None and self.running is not None and not self.running.done():
            self.typing = asyncio.ensure_future(self._typing_loop(self.running))

    async def pause_typing(self) -> None:
        """Before a question to the user (approve.py): the typing line makes room for it."""
        if self.typing is not None and not self.typing.done():
            self._exit_prompt()
            try:
                await self.typing
            except Exception:
                pass
        self.typing = None

    def thinking(self, arg: str) -> None:
        level = arg.strip().lower()
        if not level:
            self.say(f"thinking: {self.agent.thinking or 'the config default'} (/thinking {'|'.join(THINKING)})")
        elif level in THINKING:
            self.agent.thinking = "" if level == "default" else level
            self.say(f"thinking: {self.agent.thinking or 'the config default'}")
        else:
            self.say(f"usage: /thinking {'|'.join(THINKING)}", "warn")

    def new_conversation(self) -> None:
        self.agent.reset([], sessions.Session(self.notes, self.agent.model_id))

    def resume(self, arg: str) -> None:
        arg = arg.strip()
        if not arg:
            self.listed = sessions.listing(self.notes)
            if not self.listed:
                self.say("no conversations of this project yet")
                return
            rows = [f"  {i}. {l.started}  {l.messages:>4} msgs  task {l.task or '?'}  {l.first}"
                    for i, l in enumerate(self.listed, 1)]
            self.console.print("Conversations, newest first (/resume <n> continues one):\n" + "\n".join(rows),
                               markup=False, highlight=False)
            return
        if not arg.isdigit() or not (self.listed or sessions.listing(self.notes)):
            self.say("usage: /resume, then /resume <n>", "warn")
            return
        listed = self.listed or sessions.listing(self.notes)
        n = int(arg)
        if not 1 <= n <= len(listed):
            self.say(f"no conversation {n}: /resume lists them", "warn")
            return
        self.continue_from(listed[n - 1].path)

    def continue_from(self, path: str) -> None:
        meta, messages, model = sessions.load(path)
        session = sessions.Session(self.notes, model or self.agent.model_id, id=meta.get("id") or "x",
                                   started=meta.get("started") or "", path=path, written=True)
        self.agent.reset(messages, session)
        for m in self.models:
            if m.id == model and model != self.agent.model_id:
                self.agent.switch(m.id, m.max_tokens, m.context_window)
        last = next((m.get("content") for m in reversed(messages) if m.get("role") == "assistant" and m.get("content")), "")
        self.last = last or ""
        self.say(f"continuing {os.path.basename(path)}: {len(messages)} messages"
                 + (f"; it ended with: {' '.join(str(last).split())[:200]}" if last else ""))

    def model(self, arg: str) -> None:
        arg = arg.strip()
        if not arg:
            rows = [f"  {'*' if m.id == self.agent.model_id else ' '} {m.id}  (context {m.context_window:,}, reply "
                    f"{m.max_tokens:,})" for m in self.models]
            self.console.print("Models (/model <id> switches):\n" + ("\n".join(rows) or "  (model.list is empty)"),
                               markup=False, highlight=False)
            return
        for m in self.models:
            if m.id == arg:
                self.agent.switch(m.id, m.max_tokens, m.context_window)
                self.say(f"model: {m.id}")
                return
        self.say(f"no model {arg} in model.list of the config (/model lists them)", "warn")

    def say(self, text: str, style: str = "note") -> None:
        self.console.print(f"[{style}]{_esc(text)}[/{style}]")

    def help(self) -> None:
        rows = [*BUILTIN.items(), *((f"{n} {c.hint}".strip(), c.description) for n, c in self.prompts.items())]
        width = max(len(r[0]) for r in rows) + 2
        lines = [f"  /{name:<{width}}{desc}" for name, desc in rows]
        self.console.print("Commands:\n" + "\n".join(lines) +
                           "\n\nKeys:\n"
                           "  Enter            send; while the agent works: a hint for its next step (+text: after it)\n"
                           "  Esc, Enter       a new line\n"
                           "  Tab              complete a command\n"
                           "  Ctrl+C           while the agent works: stop it\n"
                           "                   at the prompt: clear the line; on an empty line: quit, saving the\n"
                           "                   project memory first; again while it saves: quit without it\n"
                           "  Ctrl+D, /quit    quit, saving the project memory first",
                           markup=False, highlight=False)

    async def distill(self, cases: list) -> None:
        for c in cases:
            self.say(f"project memory: the model distills the case of task {c.task}…")
            self.saving_since, self.saving_task = time.monotonic(), c.task
            try:
                said = await memory.distill(self.notes, c, self.agent.ask)
            except ModelError as e:
                said = f"project memory: model error ({e}); /memory distill tries again"
            if said:
                self.say(said)
        self.saving_task = ""

    def save_in_background(self, cases: list) -> None:
        """The memory is updated while the user goes on (after any update still running)."""
        if not cases:
            return
        before = self.background

        async def go():
            if before is not None:
                try:
                    await before
                except BaseException:
                    pass
            await self.distill(cases)
        self.background = asyncio.ensure_future(go())

    async def memory(self, arg: str) -> None:
        what = arg.strip() or "status"
        waiting = memory.pending(self.notes)
        if what == "distill":
            if waiting:
                self.save_in_background(waiting)
            else:
                self.say("project memory: nothing waiting")
            return
        size = len(memory._read(layout.memory_path(self.notes)))
        updated = memory.read_state(self.notes).get("updatedAt", "never")
        self.say(f"project memory: {layout.memory_path(self.notes)}, {size} characters, updated {str(updated)[:16]}; "
                 f"{len(memory.topic_names(self.notes))} topic(s); {len(waiting)} finished task(s) waiting to be "
                 "distilled (/memory distill)")

    def show_thoughts(self, limit: int = 6000) -> None:
        text = self.render.thoughts_now()
        if not text:
            self.say("no thinking yet (or the model sends none)")
            return
        if len(text) > limit:
            self.say(f"(the last {limit:,} of {len(text):,} characters)")
            text = text[-limit:]
        self.render._gutter(text)

    def show_case(self) -> None:
        c = self.agent.focus.case if self.agent.focus else None
        if c is None or not c.opened:
            self.say("no case open for this task (/investigate and /review open one; or ask the agent to)")
            return
        from rich.markdown import Markdown
        self.console.print(Markdown(c.markdown()))

    async def task(self, arg: str) -> None:
        words = arg.split()
        what = words[0] if words else "status"
        if what == "status":
            self.say(tasks.status(self.notes))
            return
        keep: tuple[str, ...] = ()
        if words[1:2] == ["--keep"]:
            keep = tuple(words[2:])
        elif words[1:]:
            what = "?"
        if what not in ("new", "clear"):
            self.say("usage: /task [status|new [--keep file…]]", "warn")
            return
        old = self.agent.focus.case if self.agent.focus else None
        done = tasks.new_task(self.notes, template("current-task.md"), keep=keep)
        if done is None:
            self.say("a memory update holds the lock; try /task new again in a moment", "warn")
            return
        self.new_conversation()
        self.agent.ctx.task_dir = os.path.relpath(layout.task_dir(self.notes, done["id"]), self.notes)
        archived = f"archived: {done['archived']}" if done["archived"] else "there was no current task"
        if done["inbox"]:
            archived += f"; inbox/ ({len(done['inbox'])} files) moved to the old task's folder"
        self.say(f"{archived}; new task: {layout.task_path(self.notes)} (write it, then ask); a new conversation started")
        if old is not None and old.opened:
            if old.queries:
                tasks.append_queries(self.notes, old.task, old.queries)
            self.save_in_background([old])

    async def turn(self, prompt: str, require: str | None = None) -> None:
        loop = asyncio.get_running_loop()
        self.log.submit(prompt)
        self.render.begin()
        run = asyncio.ensure_future(self.agent.run(prompt, self.render, require))
        self.running = run
        run.add_done_callback(lambda _: self._exit_prompt())
        self.start_typing()
        try:
            loop.add_signal_handler(signal.SIGINT, run.cancel)
        except (NotImplementedError, RuntimeError):
            pass
        finished = False
        try:
            answer = await run
            finished = True
            if answer:
                self.last = answer
        except asyncio.CancelledError:
            self.render.end_text()
            self.say("stopped", "warn")
        except ModelError as e:
            self.render.end_text()
            self.say(f"model error{f' {e.status}' if e.status else ''}: {e}", "err")
        finally:
            try:
                loop.remove_signal_handler(signal.SIGINT)
            except (NotImplementedError, RuntimeError):
                pass
            await self.pause_typing()
            self.running = None
            self.log.finish(finished)
            if self.agent.steering:                 # typed after its last step
                if finished:
                    self.follow[:0] = list(self.agent.steering)      # it goes next
                else:
                    self.say(f"{len(self.agent.steering)} hint(s) not given: the run stopped", "warn")
                self.agent.steering.clear()
        u = self.agent.usage
        self.console.print()
        self.say(f"── {u.last_prompt:,} tokens of context · {u.prompt:,} in, {u.completion:,} out so far")

    async def inbox(self, arg: str) -> None:
        words = arg.split(maxsplit=1)
        items = inbox.archived(self.notes)
        if not words:
            size, files = inbox.current(self.notes)
            rows = [f"  {a.task}  {inbox.human(a.size):>9}  {a.files} files  archived {a.when:%Y-%m-%d}" for a in items]
            total = sum(a.size for a in items)
            self.console.print(f"inbox/ now: {files} files, {inbox.human(size)}\n"
                               f"Finished tasks' files: {inbox.human(total)}" + ("\n" + "\n".join(rows) if rows else "")
                               + "\n/inbox clean <task id>|older <days>|all deletes them (their lists stay)",
                               markup=False, highlight=False)
            return
        if words[0] != "clean" or len(words) < 2:
            self.say("usage: /inbox, /inbox clean <task id>|older <days>|all", "warn")
            return
        chosen = inbox.select(items, words[1])
        if isinstance(chosen, str):
            self.say(chosen, "warn")
            return
        if not chosen:
            self.say("nothing to delete")
            return
        listed = ", ".join(f"{a.task} ({inbox.human(a.size)})" for a in chosen)
        approve = self.agent.ctx.extra.get("approve")
        question = (f"Delete the raw files of {len(chosen)} finished task(s): {listed}? "
                    "Their lists (inbox.md), reports, case files and the memory stay.")
        choices = [("yes", "Delete them"), ("no", "Keep them")]
        answer = await approve.ask(question, choices) if hasattr(approve, "ask") else "no"
        if answer != "yes":
            self.say("kept")
            return
        self.say(f"deleted, {inbox.human(inbox.delete(chosen))} freed")

    def to_save(self) -> list:
        """Cases whose findings aren't in the memory yet: finished tasks', and the current one's so far."""
        cases = memory.pending(self.notes)
        current = self.agent.focus.case if self.agent.focus is not None else None
        if current is not None and current.opened and (current.evidence or current.hypotheses) \
                and not current.up_to_date():
            cases.append(current)
        return cases

    async def leave(self) -> None:
        """Quitting: the project memory first (an update running in the background, then what is left);
        Ctrl+C meanwhile quits without it."""
        running = self.background is not None and not self.background.done()
        cases = self.to_save()
        if not cases and not running:
            return
        self.say("saving the project memory before quitting… (Ctrl+C: quit without it)")
        loop = asyncio.get_running_loop()
        before = self.background

        async def everything():
            if before is not None and not before.done():
                await before
            await self.distill(self.to_save())
        self.saving = asyncio.ensure_future(everything())
        try:
            loop.add_signal_handler(signal.SIGINT, self.saving.cancel)
        except (NotImplementedError, RuntimeError):
            pass
        try:
            await self.saving
        except asyncio.CancelledError:
            if before is not None and not before.done():
                before.cancel()
            self.say("quitting without saving the memory: the next start offers it (/memory distill)", "warn")
        finally:
            try:
                loop.remove_signal_handler(signal.SIGINT)
            except (NotImplementedError, RuntimeError):
                pass
            self.saving = None

    async def compact(self, instructions: str = "") -> None:
        try:
            if not await self.agent.compact(self.render, force=True, instructions=instructions.strip()):
                self.say("nothing to compact yet")
        except ModelError as e:
            self.say(f"model error: {e}", "err")

    async def handle(self, text: str) -> bool:
        """False: quit."""
        cmd = split(text)
        if cmd is None:
            await self.turn(text)
            return True
        name, arg = cmd
        if name in ("quit", "exit", "q"):
            return False
        if name == "help":
            self.help()
        elif name == "new":
            self.new_conversation()
            self.say("new conversation")
        elif name == "resume":
            self.resume(arg)
        elif name == "model":
            self.model(arg)
        elif name == "compact":
            await self.compact(arg)
        elif name == "thinking":
            self.thinking(arg)
        elif name == "inbox":
            await self.inbox(arg)
        elif name == "copy":
            self.say(copy_to_clipboard(self.last) if self.last else "nothing to copy yet")
        elif name == "task":
            await self.task(arg)
        elif name == "case":
            self.show_case()
        elif name == "thoughts":
            self.show_thoughts()
        elif name == "memory":
            await self.memory(arg)
        elif name in self.prompts:
            command = self.prompts[name]
            await self.turn(command.expand(arg), "case_open" if command.case else None)
        else:
            self.say(f"unknown command /{name} (/help)", "err")
        return True

    async def run(self, history_file: str, banner: str, resume: str | None = None) -> None:
        os.makedirs(os.path.dirname(history_file), exist_ok=True)
        keys = KeyBindings()

        @keys.add("escape", "enter")
        def _(event):
            event.current_buffer.insert_text("\n")

        @keys.add("c-c")
        def _(event):
            # Typed text: cleared. An empty line: quit (or, while the agent works, stop it)
            if event.current_buffer.text:
                event.current_buffer.reset()
            else:
                event.app.exit(exception=KeyboardInterrupt())

        session = self.session = PromptSession(history=FileHistory(history_file), key_bindings=keys,
                                               completer=Commands(self.prompts, [m.id for m in self.models]),
                                               complete_while_typing=False, bottom_toolbar=self.toolbar,
                                               style=toolbar_style(), include_default_pygments_style=False,
                                               refresh_interval=0.5,
                                               multiline=False, prompt_continuation="  ")
        self.console.print(banner)
        self.say(tasks.status(self.notes))
        waiting = memory.pending(self.notes)
        if waiting:
            self.say(f"{len(waiting)} finished task(s) whose findings aren't in the project memory yet: "
                     "/memory distill puts them there")
        if resume:
            self.continue_from(resume)
        approve = self.agent.ctx.extra.get("approve")
        if hasattr(approve, "before"):
            approve.before, approve.after = self.pause_typing, self.start_typing
        with patch_stdout(raw=True):
            while True:
                if self.follow:
                    line = self.follow.pop(0)
                    self.say(f"next from the queue: {line[:200]}")
                else:
                    try:
                        line = await session.prompt_async("› ")
                    except (KeyboardInterrupt, EOFError):
                        await self.leave()
                        return
                if line.strip() and not await self.handle(line.strip()):
                    await self.leave()
                    return
