"""The case file of a task: the state of an investigation, kept by the harness apart from the
conversation, so neither a long run nor a compaction can wash it out.

  question, done_when, scope (in / out)       set by case_open, confirmed by the user
  hypotheses   H1… with a status (open, testing, confirmed, rejected) and what would refute them
  evidence     E1…: a claim and its source (path:line, a commit, a ticket, a page, a file of inbox/)
  parked       side questions noted instead of followed
  next         the next step
  queries      data asked of the user (request_data): the SQL, why, the file it came back in
  counters     tool calls of the task, calls since the last progress, checkpoints

Stored in .context/state/cases/<task>.json (the harness's: the agent's write tools can't reach it),
shown to people as tasks/<task>/case.md. pinned() is the short form the harness puts at the end of
every request.
"""

from __future__ import annotations

import datetime as dt
import json
import os
from dataclasses import asdict, dataclass, field

from .workspace import layout
from .workspace.tasks import write_atomic

STATUSES = ("open", "testing", "confirmed", "rejected")


def _now() -> str:
    return dt.datetime.now().isoformat(timespec="seconds")


def state_path(notes: str, task: str) -> str:
    return os.path.join(layout.state_dir(notes), "cases", f"{task}.json")


def md_path(notes: str, task: str) -> str:
    return os.path.join(layout.task_dir(notes, task), "case.md")


@dataclass
class Case:
    task: str
    question: str = ""
    done_when: str = ""
    scope_in: list[str] = field(default_factory=list)
    scope_out: list[str] = field(default_factory=list)
    hypotheses: list[dict] = field(default_factory=list)
    evidence: list[dict] = field(default_factory=list)
    parked: list[dict] = field(default_factory=list)
    next: str = ""
    queries: list[dict] = field(default_factory=list)
    calls: int = 0
    since_progress: int = 0
    checkpoints: int = 0
    extra_budget: int = 0
    budget_asked: int = 0        # the limit at which the user was last asked about the budget
    opened: str = ""
    distilled: str = ""          # the fingerprint of what went into the project's memory last (signature())
    read: list[str] = field(default_factory=list)       # Jira keys the case's tools read or listed
    critic: list[dict] = field(default_factory=list)    # the critic's verdicts: {"at", "verdict", "notes"}

    # ------------------------------------------------------------------ storage

    @classmethod
    def load(cls, notes: str, task: str) -> "Case":
        try:
            with open(state_path(notes, task), encoding="utf-8") as f:
                data = json.load(f)
        except (FileNotFoundError, ValueError):
            return cls(task)
        known = {k: v for k, v in data.items() if k in cls.__dataclass_fields__}
        return cls(**{**known, "task": task})

    def save(self, notes: str) -> None:
        write_atomic(state_path(notes, self.task), json.dumps(asdict(self), ensure_ascii=False, indent=1))
        if self.opened:
            write_atomic(md_path(notes, self.task), self.markdown())

    # ------------------------------------------------------------------ changes

    def hypothesis(self, text: str, status: str, refute_by: str, hid: str = "") -> dict:
        if status not in STATUSES:
            raise ValueError(f"status must be one of {', '.join(STATUSES)}")
        if hid:
            for h in self.hypotheses:
                if h["id"] == hid:
                    h.update({k: v for k, v in (("text", text), ("status", status), ("refute_by", refute_by)) if v})
                    h["at"] = _now()
                    return h
            raise ValueError(f"no hypothesis {hid}; they are: {', '.join(h['id'] for h in self.hypotheses) or 'none'}")
        h = {"id": f"H{len(self.hypotheses) + 1}", "text": text, "status": status, "refute_by": refute_by, "at": _now()}
        self.hypotheses.append(h)
        return h

    def add_evidence(self, claim: str, source: str, hypothesis: str = "") -> dict:
        if hypothesis and hypothesis not in {h["id"] for h in self.hypotheses}:
            raise ValueError(f"no hypothesis {hypothesis}")
        e = {"id": f"E{len(self.evidence) + 1}", "claim": claim, "source": source, "hypothesis": hypothesis, "at": _now()}
        self.evidence.append(e)
        return e

    def progress(self) -> None:
        self.since_progress = 0

    # ------------------------------------------------------------------ views

    def counts(self) -> str:
        by = {s: sum(1 for h in self.hypotheses if h["status"] == s) for s in STATUSES}
        return ", ".join(f"{n} {s}" for s, n in by.items() if n) or "none"

    def pinned(self, budget: int, checkpoint: int, reports: str = "") -> str:
        """The short form for the end of every request."""
        if not self.opened:
            return ""
        lines = [f"Question: {self.question}", f"Done when: {self.done_when}"]
        if reports:
            lines.append(f"Reports: write them with `write` to {reports}/<name>.md (relative: tasks/{self.task}/…)")
        if self.scope_in or self.scope_out:
            lines.append(f"Scope: {', '.join(self.scope_in) or '-'}" + (f"; out: {', '.join(self.scope_out)}" if self.scope_out else ""))
        for h in self.hypotheses:
            n = sum(1 for e in self.evidence if e.get("hypothesis") == h["id"])
            lines.append(f"{h['id']} [{h['status']}] {h['text']} — {n} evidence")
        if self.parked:
            lines.append(f"Parked: {len(self.parked)} (they go into the report, not into this run)")
        lines.append(f"Evidence so far: {len(self.evidence)}")
        if self.next:
            lines.append(f"Next: {self.next}")
        limit = budget + self.extra_budget
        lines.append(f"Budget: {self.calls}/{limit} tool calls · {self.since_progress} since the last new evidence "
                     "or hypothesis change")
        if self.calls >= limit:
            lines.append("THE BUDGET IS USED UP: stop exploring. Write the report now from the evidence you have; "
                         "what is not established goes under open questions.")
        elif self.since_progress >= checkpoint:
            lines.append(f"CHECKPOINT: {self.since_progress} tool calls without new evidence. Before the next call, "
                         "say in two lines: is your current path needed to answer the question above? Then either "
                         "record what you found (evidence), change a hypothesis, park the side question (park), "
                         "or write the report with what is established.")
        return "<case>\n" + "\n".join(lines) + "\n</case>"

    def markdown(self) -> str:
        out = [f"# Case of task {self.task}", "", f"**Question:** {self.question}", "",
               f"**Done when:** {self.done_when}", ""]
        if self.scope_in or self.scope_out:
            out += [f"**Scope:** {', '.join(self.scope_in) or '-'}"
                    + (f"; out of scope: {', '.join(self.scope_out)}" if self.scope_out else ""), ""]
        out += ["## Hypotheses", ""]
        for h in self.hypotheses or []:
            out.append(f"- **{h['id']}** [{h['status']}] {h['text']}"
                       + (f" — refuted if: {h['refute_by']}" if h.get("refute_by") else ""))
        if not self.hypotheses:
            out.append("(none yet)")
        out += ["", "## Evidence", ""]
        for e in self.evidence or []:
            out.append(f"- **{e['id']}**{' (' + e['hypothesis'] + ')' if e.get('hypothesis') else ''} {e['claim']} "
                       f"— source: {e['source']}")
        if not self.evidence:
            out.append("(none yet)")
        if self.parked:
            out += ["", "## Parked (to look at separately)", "", *(f"- {p['question']}" for p in self.parked)]
        if self.queries:
            out += ["", "## Data asked of the user", ""]
            for q in self.queries:
                out += [f"- **{q['id']}** {q['why']} — {q.get('status', 'asked')}"
                        + (f", result in inbox/{q['file']}" if q.get("file") else ""), "", "  ```sql",
                        *("  " + line for line in q["sql"].splitlines()), "  ```"]
        if self.next:
            out += ["", f"**Next:** {self.next}"]
        if self.critic:
            last = self.critic[-1]
            out += ["", f"**Critic ({last['at'][:16]}):** {last['verdict']}", "", last.get("notes", "")]
        out += ["", f"_{self.calls} tool calls, {self.checkpoints} checkpoint(s)._", ""]
        return "\n".join(out)

    def signature(self) -> str:
        """A fingerprint of what the memory gets from this case: unchanged, nothing to distill again."""
        import hashlib
        return hashlib.sha256(self.digest().encode()).hexdigest()

    def up_to_date(self) -> bool:
        """Its findings are in the memory as they are now. (A date instead of a fingerprint: distilled
        by an earlier version, when the task ended; taken as up to date.)"""
        if not self.distilled:
            return False
        if len(self.distilled) != 64:
            return True
        return self.distilled == self.signature()

    def digest(self) -> str:
        """What the memory gets from the case: the established, the rejected, the open."""
        out = [f"Task {self.task}. Question: {self.question}"]
        for h in self.hypotheses:
            ev = [e for e in self.evidence if e.get("hypothesis") == h["id"]]
            out.append(f"Hypothesis {h['id']} [{h['status']}]: {h['text']}")
            out += [f"  evidence: {e['claim']} (source: {e['source']}, {e['at'][:10]})" for e in ev]
        loose = [e for e in self.evidence if not e.get("hypothesis")]
        if loose:
            out.append("Other facts:")
            out += [f"  {e['claim']} (source: {e['source']}, {e['at'][:10]})" for e in loose]
        if self.parked:
            out.append("Open questions parked: " + "; ".join(p["question"] for p in self.parked))
        for q in self.queries:
            out.append(f"Query {q['id']} ({q['why']}): {' '.join(q['sql'].split())}")
        return "\n".join(out)
