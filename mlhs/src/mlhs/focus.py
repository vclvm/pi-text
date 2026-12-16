"""Keeping the agent on the task, by the harness rather than by the model's discipline:

  pinned       the case's short form goes at the END of every request (models weigh the end most),
               rebuilt each time and never stored, so it survives any length and any compaction
  counting     every tool call of an open case counts; evidence or a hypothesis change resets the
               count of calls "since progress"; the case tools themselves don't count
  checkpoint   at `checkpoint` calls without progress the pinned block demands a two-line check
  escalation   at twice that, the user is asked (interactive) to let it go on, have it report or
               stop it; headless, it is told to report
  budget       at `budget` calls the pinned block says to write the report; the user may add more
               (interactive); `HARD_OVER` calls past it the run ends

The agent calls after_step() once the tool calls of a reply are done: None, or ("say", text) to add
to the conversation, or ("stop", text) to end the run.
"""

from __future__ import annotations

from typing import Awaitable, Callable

import os

from . import check
from .case import Case, _now
from .workspace import layout

CASE_TOOLS = {"case_open", "hypothesis", "evidence", "park", "next_step", "request_data"}
JIRA_TOOLS = {"jira_issue", "jira_related", "jira_search"}
CHECK_ROUNDS = 2
BUDGET = 80
CHECKPOINT = 8
MORE = 40
HARD_OVER = 20

Ask = Callable[[str, list[tuple[str, str]]], Awaitable[str]]


class Focus:
    def __init__(self, notes: str, budget: int = BUDGET, checkpoint: int = CHECKPOINT, ask: Ask | None = None,
                 project: str = "", verify: bool = True, critic: bool = True, jira: bool = False):
        self.notes, self.budget, self.checkpoint, self.ask = notes, budget, checkpoint, ask
        self.project, self.verify, self.critic, self.jira = project, verify, critic, jira
        self._case: Case | None = None
        self.start_run()

    def start_run(self) -> None:
        self.reports: set[str] = set()       # report files written or edited in this run
        self.rounds = 0                      # check rounds of this run
        self.criticized = False

    @property
    def case(self) -> Case:
        task = layout.task_id(self.notes)
        if self._case is None or self._case.task != task:
            self._case = Case.load(self.notes, task)
        return self._case

    def save(self) -> None:
        self.case.save(self.notes)

    def limit(self) -> int:
        return self.budget + self.case.extra_budget

    def pinned(self) -> str:
        return self.case.pinned(self.budget, self.checkpoint, layout.task_dir(self.notes, self.case.task))

    def on_tool(self, name: str, args: object = None, result: str = "") -> None:
        c = self.case
        if not c.opened or name in CASE_TOOLS:
            return
        c.calls += 1
        c.since_progress += 1
        if name in JIRA_TOOLS and not result.startswith("Error:"):
            for key in check.KEY.findall(result):
                if key not in c.read:
                    c.read.append(key)
        if name in ("write", "edit") and isinstance(args, dict) and not result.startswith("Error:"):
            path = str(args.get("path") or "")
            full = os.path.normpath(path if os.path.isabs(path) else os.path.join(self.notes, path))
            folder = layout.task_dir(self.notes, c.task)
            if full.startswith(folder + os.sep) and full.endswith(".md") and os.path.basename(full) != "case.md":
                self.reports.add(full)
        self.save()

    async def before_end(self, ask, on) -> str | None:
        """The run is about to end: verify the reports it wrote, then ask the critic. A message back
        means the model goes on with it."""
        c = self.case
        if not c.opened or not self.reports:
            return None
        reports = {}
        for p in sorted(self.reports):
            try:
                with open(p, encoding="utf-8", errors="replace") as f:
                    reports[p] = f.read()
            except OSError:
                pass
        if not reports:
            return None
        if self.verify and self.rounds < CHECK_ROUNDS:
            allowed = " ".join([c.question, c.done_when, _task_text(self.notes)])
            found = check.problems(reports, check.Files(self.project, self.notes), set(c.read), allowed, self.jira)
            if found:
                self.rounds += 1
                on("check", {"problems": found})
                return check.fix_message(found)
            on("check", {"problems": []})
        if self.critic and not self.criticized:
            self.criticized = True
            on("critic", {"verdict": "…"})
            reply = await ask(check.critic_request(c.question, c.done_when, c.evidence, reports), 2048)
            verdict, notes = check.verdict(reply)
            c.critic.append({"at": _now(), "verdict": verdict or "?", "notes": notes[:2000]})
            self.save()
            on("critic", {"verdict": verdict or "?", "notes": notes})
            if verdict in ("partly", "misses"):
                return ("[mlhs critic] A reviewer who saw only the question, 'done when', the evidence and the "
                        f"report says it {verdict} answers the question:\n{notes}\nFix the report where the "
                        "critic is right (find what is missing, or say plainly that it couldn't be established); "
                        "where it isn't, leave it. Then finish.")
        return None

    async def after_step(self) -> tuple[str, str] | None:
        c = self.case
        if not c.opened:
            return None
        limit = self.limit()
        if c.calls >= limit + HARD_OVER:
            return ("stop", f"Stopped: {c.calls} tool calls, {HARD_OVER} past the case's budget. The case file "
                            f"({layout.task_dir(self.notes, c.task)}/case.md) has what was established.")
        if c.calls >= limit and c.budget_asked != limit and self.ask is not None:
            c.budget_asked = limit
            self.save()
            answer = await self.ask(
                f"The case used its budget of {limit} tool calls ({len(c.evidence)} evidence, hypotheses: "
                f"{c.counts()}). Give it more, or have it write the report now?",
                [("more", f"{MORE} more calls"), ("wrap", "Write the report with what is established")])
            if answer == "more":
                c.extra_budget += MORE
                self.save()
                return ("say", f"[mlhs] The user gave the case {MORE} more tool calls. Keep to the question.")
            return ("say", "[mlhs] The user asks for the report now, from the evidence so far.")
        if c.since_progress >= 2 * self.checkpoint:
            c.checkpoints += 1
            c.since_progress = 0
            self.save()
            if self.ask is None:
                c.extra_budget = c.calls - self.budget              # the budget counts as used up from here
                self.save()
                return ("say", f"[mlhs] {2 * self.checkpoint} tool calls without new evidence. Stop exploring and "
                               "write the report with what is established; the rest goes under open questions.")
            answer = await self.ask(
                f"{2 * self.checkpoint} tool calls without new evidence or a hypothesis change. "
                f"Next step it named: {c.next or '(none)'}. Let it go on?",
                [("go", "Go on (the count starts again)"), ("wrap", "Write the report with what is established"),
                 ("stop", "Stop now")])
            if answer == "go":
                return ("say", "[mlhs] The user lets you go on. Keep to the question; record what you find.")
            if answer == "wrap":
                return ("say", "[mlhs] The user asks for the report now, from the evidence so far.")
            return ("stop", "Stopped by the user at a checkpoint.")
        return None


def _task_text(notes: str) -> str:
    try:
        with open(layout.task_path(notes), encoding="utf-8", errors="replace") as f:
            return f.read()
    except FileNotFoundError:
        return ""
