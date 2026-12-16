"""Compaction: when the conversation nears the model's context, the older part is replaced by a
summary the model writes (one request, without tools), and the newest messages stay as they are.

When: before a request, when the conversation (the router's last count, or an estimate from the
characters added since) plus the reply's room passes THRESHOLD of the context window; or on /compact.
What stays: the last messages worth about KEEP of the window, cut where the history can be cut (a
user message, or an assistant message whose tool calls all have their results after it), never
fewer than the current user turn.
The summary keeps what the work needs to go on; the agent's checklist in .context/scratch/ is the
other anchor (the system prompt tells it to keep one).
"""

from __future__ import annotations

import json
from typing import Awaitable, Callable

THRESHOLD = 0.8
KEEP = 0.3
CHARS_PER_TOKEN = 3.5
TOOL_RESULT_CHARS = 1500       # of each tool result in the text the summary is written from
SUMMARY_TOKENS = 4096
MIN_NEW = 8                    # messages after a compaction before the next automatic one

INSTRUCTIONS = """You summarize an agent's conversation so that the agent can continue the work from
your summary alone: the older messages will be replaced by it. Write in English, as compact notes:

## Goal
What the user asked for, with their exact constraints and wording where it matters.
## Done so far
What was read, found and written (file paths, report paths, Jira keys, branches, commits), and the
conclusions with their evidence (path:line).
## Decisions and facts
What was decided or established and why; what turned out wrong and should not be tried again.
## Open
What is left to do, in order, and open questions to the user.

No preamble, no closing remarks. Don't invent anything that isn't in the conversation."""


def estimate(messages: list[dict]) -> int:
    return int(len(json.dumps(messages, ensure_ascii=False)) / CHARS_PER_TOKEN)


def needed(messages: list[dict], last_prompt: int, counted: int, window: int, reply: int) -> bool:
    """last_prompt: the router's count for the first `counted` messages; the rest is estimated."""
    size = (last_prompt + estimate(messages[counted:])) if last_prompt else estimate(messages)
    return size + reply > THRESHOLD * window


def cut_point(messages: list[dict], keep_tokens: int) -> int:
    """The index from which messages stay (the earliest whose tail fits keep_tokens); 0 = nothing
    to compact. One long run of tool calls can be cut inside: the user's request is kept apart."""
    candidates = [i for i in safe_starts(messages) if i > 0]
    for i in candidates:
        if estimate(messages[i:]) <= keep_tokens:
            return i
    return candidates[-1] if candidates else 0


def safe_starts(messages: list[dict]) -> list[int]:
    """Where the history may start: not at a tool result, and with no tool call before it unanswered."""
    out, open_calls = [], set()
    for i, m in enumerate(messages):
        if m.get("role") != "tool" and not open_calls:
            out.append(i)
        for c in m.get("tool_calls") or []:
            open_calls.add(c.get("id"))
        if m.get("role") == "tool":
            open_calls.discard(m.get("tool_call_id"))
    return out


def transcript(messages: list[dict], budget_chars: int) -> str:
    """The messages as text for the summary, tool results shortened; the oldest dropped if too long."""
    parts = []
    for m in messages:
        role = m.get("role")
        content = m.get("content") if isinstance(m.get("content"), str) else json.dumps(m.get("content"))
        if role == "tool":
            text = content if len(content) <= TOOL_RESULT_CHARS else content[:TOOL_RESULT_CHARS] + " … [shortened]"
            parts.append(f"[tool result: {m.get('name') or '?'}]\n{text}")
        elif role == "assistant":
            calls = "; ".join(f"{(c.get('function') or {}).get('name')}({(c.get('function') or {}).get('arguments')})"
                              for c in m.get("tool_calls") or [])
            parts.append(f"[assistant]\n{content}" + (f"\n[calls] {calls}" if calls else ""))
        else:
            parts.append(f"[{role}]\n{content}")
    text = "\n\n".join(parts)
    return text if len(text) <= budget_chars else "[… the oldest part left out]\n" + text[-budget_chars:]


Ask = Callable[[list[dict], int], Awaitable[str]]


async def compact(messages: list[dict], window: int, ask: Ask, keep: float = KEEP,
                  instructions: str = "") -> tuple[str, int] | None:
    """(summary, how many messages stay at the end), or None when there's nothing to compact."""
    start = cut_point(messages, int(window * keep))
    if start <= 0:
        return None
    budget = int((window - SUMMARY_TOKENS) * 0.7 * CHARS_PER_TOKEN)
    system = INSTRUCTIONS + (f"\n\nThe user asks that the summary keep, above all: {instructions}" if instructions else "")
    request = [{"role": "system", "content": system},
               {"role": "user", "content": "The conversation to summarize:\n\n" + transcript(messages[:start], budget)}]
    summary = (await ask(request, SUMMARY_TOKENS)).strip()
    if not summary:
        return None
    # The request the agent works on now stays word for word, even when it falls into the summary
    last_user = max((i for i, m in enumerate(messages) if m.get("role") == "user"), default=-1)
    if 0 <= last_user < start and isinstance(messages[last_user].get("content"), str):
        summary += "\n\n## The user's current request, word for word\n\n" + messages[last_user]["content"]
    return summary, len(messages) - start
