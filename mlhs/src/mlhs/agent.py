"""The agent loop: send the conversation to the model, run the tool calls it makes, give it the
results, until it answers without a tool call. The same loop serves the REPL and headless runs;
they differ only in what they do with the events.

Events (on(kind, data)):
  text, reasoning        a piece of the reply as it streams
  tool_start             {"id", "name", "args", "summary"}
  tool_end               {"id", "name", "result"}
  usage                  the router's usage of one model request
  compacting, compacted  {"messages": how many were summarized, "kept": how many stay}
  steered                {"text": what the user typed while the agent worked, now given to it}
  turn_end               {"text": the final answer}

Every message goes to the session (sessions.py) as soon as it exists; compaction (compaction.py)
runs before a request that would come near the context window.
"""

from __future__ import annotations

import asyncio
import json
import re
from dataclasses import dataclass, field
from typing import Any, Callable

from . import compaction
from .focus import Focus
from .model import Model
from .sessions import Session, summary_message
from .tools import Context, Registry

Events = Callable[[str, Any], None]
# What a model sometimes leaves of the text protocol around its calls (a closing tag on its own)
LEFTOVER = re.compile(r"</?(?:mlhs_tool_call|pi_tool_call|tool_call)\b[^>]*>")


def clean(text: str) -> str:
    return re.sub(r"\n{3,}", "\n\n", LEFTOVER.sub("", text)).strip()
MAX_STEPS = 200   # model requests in one run; a run that needs more is stuck


@dataclass
class Usage:
    prompt: int = 0
    completion: int = 0
    last_prompt: int = 0      # the size of the conversation at the last request

    def add(self, u: dict) -> None:
        p = int(u.get("prompt_tokens") or u.get("input_tokens") or 0)
        c = int(u.get("completion_tokens") or u.get("output_tokens") or 0)
        self.prompt += p
        self.completion += c
        if p:
            self.last_prompt = p


def _arguments(call: dict) -> Any:
    raw = (call.get("function") or {}).get("arguments")
    if isinstance(raw, str):
        try:
            return json.loads(raw) if raw.strip() else {}
        except ValueError:
            return raw
    return raw if raw is not None else {}


@dataclass
class Agent:
    model: Model
    tools: Registry
    ctx: Context
    system: Callable[[], str]               # built before every run: the task or memory may change
    model_id: str
    max_tokens: int | None = None
    window: int = 131072
    messages: list[dict] = field(default_factory=list)
    usage: Usage = field(default_factory=Usage)
    max_steps: int = MAX_STEPS
    session: Session | None = None
    counted: int = 0            # messages the router's last prompt count covers
    since_compaction: int = -1  # messages added since the last compaction; -1: none yet
    focus: Focus | None = None  # the case file: pinned at the end of each request, counts, checkpoints
    thinking: str = ""          # reasoning_effort for every request ("" = the config's MODEL_PARAMS)
    steering: list[str] = field(default_factory=list)   # typed while the agent works: given at the next step

    def add(self, message: dict) -> None:
        self.messages.append(message)
        if self.since_compaction >= 0:
            self.since_compaction += 1
        if self.session is not None:
            self.session.message(message)

    def reset(self, messages: list[dict] | None = None, session: Session | None = None) -> None:
        """A new conversation (or a loaded one)."""
        self.messages = list(messages or [])
        self.session = session
        self.usage.last_prompt = 0
        self.counted = 0
        self.since_compaction = -1

    def switch(self, model_id: str, max_tokens: int, window: int) -> None:
        self.model_id, self.max_tokens, self.window = model_id, max_tokens, window
        self.usage.last_prompt = 0
        if self.session is not None:
            self.session.switched(model_id)

    def steer(self, text: str) -> None:
        """From the user while a run goes on: it reaches the model before its next request."""
        self.steering.append(text)

    def _take_steering(self, on: Events) -> None:
        while self.steering:
            text = self.steering.pop(0)
            self.add({"role": "user", "content": f"[The user, while you were working:] {text}"})
            on("steered", {"text": text})

    def _extra(self) -> dict:
        return {"reasoning_effort": self.thinking} if self.thinking else {}

    async def ask(self, messages: list[dict], max_tokens: int) -> str:
        """One request without tools (a compaction's summary, the memory, the critic), with the same
        thinking as the agent's own work: what it writes is what later work rests on."""
        text = []
        async for kind, value in self.model.stream(messages, [], self.model_id, max_tokens, extra=self._extra()):
            if kind == "text":
                text.append(value)
        return "".join(text)

    async def compact(self, on: Events = lambda kind, data: None, force: bool = False, instructions: str = "") -> bool:
        reply = self.max_tokens or 8192
        if not force:
            # Right after one, the newest messages alone may be near the limit: summarizing again at
            # every step would double the requests and gain little. Wait for some new ones first.
            if 0 <= self.since_compaction < compaction.MIN_NEW:
                return False
            if not compaction.needed(self.messages, self.usage.last_prompt, self.counted, self.window, reply):
                return False
        on("compacting", {"messages": len(self.messages)})
        done = await compaction.compact(self.messages, self.window, self.ask, instructions=instructions)
        if done is None:
            return False
        summary, kept = done
        before = len(self.messages)
        self.messages = [summary_message(summary)] + (self.messages[-kept:] if kept else [])
        if self.session is not None:
            self.session.compaction(summary, kept)
        self.usage.last_prompt = 0
        self.counted = 0
        self.since_compaction = 0
        on("compacted", {"messages": before - kept, "kept": kept})
        return True

    def _request(self, system: dict) -> list[dict]:
        """The messages of one request: the conversation, and the case pinned at its end (not stored)."""
        pinned = self.focus.pinned() if self.focus is not None else ""
        tail = [{"role": "user", "content": pinned}] if pinned else []
        return [system, *self.messages, *tail]

    async def run(self, prompt: str, on: Events = lambda kind, data: None, require: str | None = None) -> str:
        """require: the name of a tool the first reply must call (case_open for an investigation), unless
        the case is open already."""
        self.add({"role": "user", "content": prompt})
        system = {"role": "system", "content": self.system()}
        if self.focus is not None:
            self.focus.start_run()
        if require and self.focus is not None and self.focus.case.opened:
            require = None
        try:
            for step in range(self.max_steps):
                self._take_steering(on)
                await self.compact(on)
                text, reasoning, calls = [], [], []
                forced = require if step == 0 and require in self.tools.tools else None
                choice = {"type": "function", "function": {"name": forced}} if forced else None
                async for kind, value in self.model.stream(self._request(system), self.tools.specs(),
                                                           self.model_id, self.max_tokens, choice, self._extra()):
                    if kind == "text":
                        text.append(value)
                        on("text", value)
                    elif kind == "reasoning":
                        reasoning.append(value)
                        on("reasoning", value)
                    elif kind == "tool_calls":
                        calls = value
                    elif kind == "usage":
                        self.usage.add(value)
                        self.counted = len(self.messages)
                        on("usage", value)
                message: dict[str, Any] = {"role": "assistant", "content": clean("".join(text))}
                if reasoning:
                    message["reasoning_content"] = "".join(reasoning)
                if calls:
                    message["tool_calls"] = calls
                self.add(message)
                if not calls:
                    if self.steering:            # typed while it wrote its answer: it goes on with that
                        continue
                    if self.focus is not None:
                        more = await self.focus.before_end(self.ask, on)
                        if more:
                            self.add({"role": "user", "content": more})
                            on("focus", {"text": more.split(chr(10))[0]})
                            continue
                    on("turn_end", {"text": message["content"]})
                    return message["content"]
                for call in calls:
                    name = (call.get("function") or {}).get("name", "")
                    args = _arguments(call)
                    on("tool_start", {"id": call.get("id"), "name": name, "args": args,
                                      "summary": self.tools.describe(name, args)})
                    # Tools block (files, git): off the event loop, so Ctrl+C still lands.
                    result = await asyncio.to_thread(self.tools.call, name, args, self.ctx)
                    self.add({"role": "tool", "tool_call_id": call.get("id"), "name": name, "content": result})
                    on("tool_end", {"id": call.get("id"), "name": name, "result": result})
                    if self.focus is not None:
                        self.focus.on_tool(name, args, result)
                if self.focus is not None:
                    action = await self.focus.after_step()
                    if action and action[0] == "say":
                        self.add({"role": "user", "content": action[1]})
                        on("focus", {"text": action[1]})
                    elif action and action[0] == "stop":
                        on("turn_end", {"text": action[1]})
                        return action[1]
            note = f"Stopped after {self.max_steps} model requests in one run."
            on("turn_end", {"text": note})
            return note
        except asyncio.CancelledError:
            self._close_open_calls("interrupted by the user")
            raise

    def _close_open_calls(self, reason: str) -> None:
        """After an interruption every tool call needs a result, or the next request is malformed."""
        if not self.messages or self.messages[-1].get("role") == "user":
            return
        answered = {m.get("tool_call_id") for m in self.messages if m.get("role") == "tool"}
        for m in reversed(self.messages):
            if m.get("role") == "assistant":
                for call in m.get("tool_calls") or []:
                    if call.get("id") not in answered:
                        self.add({"role": "tool", "tool_call_id": call.get("id"),
                                              "name": (call.get("function") or {}).get("name", ""),
                                              "content": f"Error: {reason}"})
                break
