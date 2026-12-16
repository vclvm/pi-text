"""Conversations on disk, so they survive a quit or a crash and can be continued (/resume, -c).

One JSONL file per session in the project's notes, .context/sessions/<started>_<id>.jsonl, written
as it goes (every message as soon as it exists):
  {"type": "meta", "id", "started", "model", "project", "task"}
  {"type": "message", "at", "message": {...}}           the OpenAI-shaped message, as the agent has it
  {"type": "compaction", "at", "summary", "kept": n}     the messages before the last n were replaced
  {"type": "model", "at", "model"}                       /model switched
Loading replays it: a compaction leaves the summary and the n messages kept, then what came after.
The file appears with the first message: an empty session leaves nothing behind.
"""

from __future__ import annotations

import datetime as dt
import json
import os
import secrets
from dataclasses import dataclass, field

from .workspace import layout

SUMMARY_PREFIX = "[The conversation so far, summarized when it got too long]\n\n"


def sessions_dir(notes: str) -> str:
    return os.path.join(layout.context_dir(notes), "sessions")


def summary_message(summary: str) -> dict:
    return {"role": "user", "content": SUMMARY_PREFIX + summary}


@dataclass
class Session:
    notes: str
    model: str
    id: str = field(default_factory=lambda: secrets.token_hex(4))
    started: str = field(default_factory=lambda: dt.datetime.now().strftime("%Y-%m-%d_%H-%M-%S"))
    path: str = ""
    written: bool = False

    def __post_init__(self):
        if not self.path:
            self.path = os.path.join(sessions_dir(self.notes), f"{self.started}_{self.id}.jsonl")

    def _write(self, entry: dict) -> None:
        if not self.written:
            os.makedirs(os.path.dirname(self.path), exist_ok=True)
            if not os.path.exists(self.path):
                self._line({"type": "meta", "id": self.id, "started": self.started, "model": self.model,
                            "task": layout.task_id(self.notes)})
            self.written = True
        self._line(entry)

    def _line(self, entry: dict) -> None:
        with open(self.path, "a", encoding="utf-8") as f:
            f.write(json.dumps(entry, ensure_ascii=False) + "\n")

    @staticmethod
    def _now() -> str:
        return dt.datetime.now().isoformat(timespec="seconds")

    def message(self, message: dict) -> None:
        self._write({"type": "message", "at": self._now(), "message": message})

    def compaction(self, summary: str, kept: int) -> None:
        self._write({"type": "compaction", "at": self._now(), "summary": summary, "kept": kept})

    def switched(self, model: str) -> None:
        self.model = model
        if self.written:
            self._write({"type": "model", "at": self._now(), "model": model})


def load(path: str) -> tuple[dict, list[dict], str]:
    """(meta, messages, the model last used) of a session file."""
    meta: dict = {}
    messages: list[dict] = []
    model = ""
    with open(path, encoding="utf-8") as f:
        for line in f:
            try:
                entry = json.loads(line)
            except ValueError:
                continue                                 # a line cut by a crash
            kind = entry.get("type")
            if kind == "meta":
                meta = entry
                model = entry.get("model") or model
            elif kind == "message" and isinstance(entry.get("message"), dict):
                messages.append(entry["message"])
            elif kind == "compaction":
                kept = int(entry.get("kept") or 0)
                messages = [summary_message(str(entry.get("summary") or ""))] + (messages[-kept:] if kept else [])
            elif kind == "model":
                model = entry.get("model") or model
    return meta, _complete(messages), model


def _complete(messages: list[dict]) -> list[dict]:
    """A session cut while tools ran: every tool call gets a result, or the next request is malformed."""
    out = list(messages)
    answered = {m.get("tool_call_id") for m in out if m.get("role") == "tool"}
    for m in reversed(out):
        if m.get("role") == "assistant":
            for call in m.get("tool_calls") or []:
                if call.get("id") not in answered:
                    out.append({"role": "tool", "tool_call_id": call.get("id"),
                                "name": (call.get("function") or {}).get("name", ""),
                                "content": "Error: the session ended before this ran"})
            break
    return out


@dataclass
class Listed:
    path: str
    started: str
    first: str          # the first prompt, shortened
    messages: int
    task: str


def listing(notes: str, limit: int = 20) -> list[Listed]:
    """The project's sessions, newest first."""
    folder = sessions_dir(notes)
    try:
        names = sorted((n for n in os.listdir(folder) if n.endswith(".jsonl")), reverse=True)
    except FileNotFoundError:
        return []
    out = []
    for name in names[:limit]:
        path = os.path.join(folder, name)
        first, count, task = "", 0, ""
        try:
            with open(path, encoding="utf-8") as f:
                for line in f:
                    try:
                        entry = json.loads(line)
                    except ValueError:
                        continue
                    if entry.get("type") == "meta":
                        task = entry.get("task") or ""
                    elif entry.get("type") == "message":
                        count += 1
                        msg = entry["message"]
                        if not first and msg.get("role") == "user" and isinstance(msg.get("content"), str):
                            first = " ".join(msg["content"].split())[:90]
        except OSError:
            continue
        started = f"{name[:10]} {name[11:19].replace('-', ':')}"
        out.append(Listed(path, started, first, count, task))
    return out
