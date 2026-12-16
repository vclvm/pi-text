"""The case tools: the agent keeps its investigation in the case file (case.py) through these, never by
writing the file. case_open is shown to the user before the digging starts; request_data asks the
user to run a query and put its result into inbox/.
"""

from __future__ import annotations

import os

from ..case import STATUSES
from ..workspace import layout
from . import Context, Tool, schema


def _focus(ctx: Context):
    focus = ctx.extra.get("focus")
    if focus is None:
        raise ValueError("there is no case file in this run")
    return focus


def _interactive(ctx: Context) -> bool:
    return hasattr(ctx.extra.get("approve"), "text")


def _list(value) -> list[str]:
    if isinstance(value, str):
        return [v.strip() for v in value.split(",") if v.strip()]
    return [str(v).strip() for v in value or [] if str(v).strip()]


def case_open(args: dict, ctx: Context) -> str:
    focus = _focus(ctx)
    c = focus.case
    question, done = str(args.get("question") or "").strip(), str(args.get("done_when") or "").strip()
    if not question or not done:
        raise ValueError("question and done_when are required")
    c.question, c.done_when = question, done
    c.scope_in, c.scope_out = _list(args.get("scope_in")), _list(args.get("scope_out"))
    for text in _list(args.get("hypotheses")):
        if text not in {h["text"] for h in c.hypotheses}:
            c.hypothesis(text, "open", "")
    from ..case import _now
    c.opened = c.opened or _now()
    c.progress()
    focus.save()
    shown = f"{layout.task_dir(focus.notes, c.task)}/case.md"
    if not _interactive(ctx):
        return f"The case is open ({shown}). Go on with the first hypothesis."
    approve = ctx.extra["approve"]
    hyps = "\n".join(f"  {h['id']} {h['text']}" for h in c.hypotheses) or "  (none yet)"
    answer = approve(f"The case, before the digging starts:\n  Question: {c.question}\n  Done when: {c.done_when}\n"
                     f"  Scope: {', '.join(c.scope_in) or '-'}; out: {', '.join(c.scope_out) or '-'}\n{hyps}",
                     [("go", "Right, go on"), ("fix", "Correct it"), ("stop", "Stop")])
    if answer == "go":
        return f"The user confirmed the case ({shown}). Go on with the first hypothesis."
    if answer == "fix":
        correction = approve.text("What to correct:")
        return (f"The user corrects the case: {correction}\nCall case_open again with the corrected question, "
                "done_when, scope and hypotheses, then go on.")
    return "The user stopped here. Answer in one line that you stopped, and end."


def hypothesis(args: dict, ctx: Context) -> str:
    focus = _focus(ctx)
    c = focus.case
    status = str(args.get("status") or "open").strip().lower()
    hid = str(args.get("id") or "").strip().upper()
    before = next((h["status"] for h in c.hypotheses if h["id"] == hid), None)
    if status in ("confirmed", "rejected") and hid:
        ev = [e for e in c.evidence if e.get("hypothesis") == hid]
        if not ev:
            raise ValueError(f"{hid} has no evidence yet: record what {status} it with evidence first")
    text = str(args.get("text") or "").strip()
    if hid and hid not in {h["id"] for h in c.hypotheses} and text:
        hid = ""                                       # a new one, whatever id the model guessed for it
    if not hid and not text:
        raise ValueError("a new hypothesis needs its text (or give the id of one to change)")
    h = c.hypothesis(text, status, str(args.get("refute_by") or "").strip(), hid)
    if before != h["status"]:
        c.progress()
    focus.save()
    note = ""
    if h["status"] == "confirmed" and not h.get("refute_by"):
        note = " Before relying on it: what would refute it, and did you look for that?"
    return f"{h['id']} [{h['status']}] {h['text']}.{note}"


def evidence(args: dict, ctx: Context) -> str:
    focus = _focus(ctx)
    claim, source = str(args.get("claim") or "").strip(), str(args.get("source") or "").strip()
    if not claim or not source:
        raise ValueError("claim and source are required: a source is path:line, a commit, a ticket key, a page, "
                         "or a file of inbox/")
    wanted = str(args.get("hypothesis") or "").strip().upper()
    known = {h["id"] for h in focus.case.hypotheses}
    note = ""
    if wanted and wanted not in known:                # e.g. the hypothesis is created later in the same reply
        note = (f" {wanted} doesn't exist (yet: {', '.join(sorted(known)) or 'none'}), so it isn't linked; "
                "create the hypothesis, then link evidence to it in a later call.")
        wanted = ""
    e = focus.case.add_evidence(claim, source, wanted)
    focus.case.progress()
    focus.save()
    return f"{e['id']} recorded" + (f" for {e['hypothesis']}" if e["hypothesis"] else "") + "." + note


def park(args: dict, ctx: Context) -> str:
    focus = _focus(ctx)
    q = str(args.get("question") or "").strip()
    if not q:
        raise ValueError("question is required")
    from ..case import _now
    focus.case.parked.append({"question": q, "at": _now()})
    focus.save()
    return "Parked: it goes into the report's open questions. Back to the case's question."


def next_step(args: dict, ctx: Context) -> str:
    focus = _focus(ctx)
    focus.case.next = str(args.get("step") or "").strip()
    focus.save()
    return "Noted."


def request_data(args: dict, ctx: Context) -> str:
    focus = _focus(ctx)
    c = focus.case
    sql, why = str(args.get("sql") or "").strip(), str(args.get("why") or "").strip()
    if not sql or not why:
        raise ValueError("sql and why are required")
    from ..case import _now
    q = {"id": f"Q{len(c.queries) + 1}", "sql": sql, "why": why, "at": _now(), "status": "asked", "file": ""}
    c.queries.append(q)
    focus.save()
    if not _interactive(ctx):
        q["status"] = "not run (no one to run it)"
        focus.save()
        return f"{q['id']}: nobody can run it in this run. Put it under open questions, with the query."
    approve = ctx.extra["approve"]
    answer = approve(f"{q['id']}: the agent asks for data. Why: {why}\n\n{sql}\n\nRun it read-only, save the result "
                     f"in {layout.inbox_dir(focus.notes)}/ and name the file.",
                     [("done", "I put the result in inbox/"), ("skip", "Not now")])
    if answer != "done":
        q["status"] = "declined"
        focus.save()
        return f"{q['id']}: the user didn't run it. Go on without it; note it as an open question if it matters."
    name = os.path.basename(approve.text("The file's name in inbox/:").strip())
    path = os.path.join(layout.inbox_dir(focus.notes), name)
    if not name or not os.path.isfile(path):
        q["status"] = "answered, but the file wasn't found"
        focus.save()
        return f"{q['id']}: the user answered, but inbox/{name} doesn't exist; ask them in your reply."
    q["status"], q["file"] = "answered", name
    focus.save()
    return f"{q['id']}: the result is in {path}. Read it (locate first, then the part you need)."


def tools() -> list[Tool]:
    text = {"type": "string"}
    strings = {"type": "array", "items": {"type": "string"}}
    return [
        Tool("case_open", "Open the case of this task before you dig: the question in your words, what 'done' means, "
             "the scope (services, repositories, schemas, Jira projects in and out) and the first hypotheses. The "
             "user sees it and may correct it. Call it again to correct it.",
             schema({"question": text, "done_when": {"type": "string", "description": "What the answer must contain"},
                     "scope_in": strings, "scope_out": strings, "hypotheses": strings}, ["question", "done_when"]),
             case_open, lambda a: f"case: {str(a.get('question'))[:80]}"),
        Tool("hypothesis", "Add a hypothesis (no id) or change one (id, e.g. H2): status open, testing, confirmed or "
             "rejected; refute_by: what would show it wrong. Confirm or reject only with evidence recorded for it.",
             schema({"id": text, "text": text, "status": {"type": "string", "enum": list(STATUSES)},
                     "refute_by": text}), hypothesis,
             lambda a: f"hypothesis {a.get('id') or 'new'} {a.get('status') or ''}".strip()),
        Tool("evidence", "Record a finding with its source as soon as you have it: path:line, a commit, a ticket, a "
             "page, a line of a file in inbox/. Only findings recorded here count as established.",
             schema({"claim": text, "source": text, "hypothesis": {"type": "string", "description": "e.g. H1"}},
                    ["claim", "source"]), evidence, lambda a: f"evidence: {str(a.get('claim'))[:80]}"),
        Tool("park", "Note a side question instead of following it: it goes into the report's open questions.",
             schema({"question": text}, ["question"]), park, lambda a: f"park: {str(a.get('question'))[:80]}"),
        Tool("next_step", "Say what you do next and why it serves the question.",
             schema({"step": text}, ["step"]), next_step, lambda a: f"next: {str(a.get('step'))[:80]}"),
        Tool("request_data", "Ask the user to run a read-only SQL query (you can't reach the database) and put the "
             "result into inbox/. Say why the data answers part of the question.",
             schema({"sql": text, "why": text}, ["sql", "why"]), request_data,
             lambda a: f"asks the user for data: {str(a.get('why'))[:80]}"),
    ]
