"""Asking the user while the agent works (the web tools ask before a request): a tool runs in a
worker thread and calls the approver, which asks on the REPL's event loop and waits for the answer.
Ctrl+C, Ctrl+D or no terminal: the last choice (the safe one, "deny").

Headless runs get `refuse`, which never asks (and has no text(): tools see there's nobody to ask).
"""

from __future__ import annotations

import asyncio

from prompt_toolkit import PromptSession
from rich.console import Console

Choices = list[tuple[str, str]]      # (value, label); the last one is the answer when nobody answers


def refuse(question: str, choices: Choices) -> str:
    return choices[-1][0]


class Approver:
    def __init__(self, loop: asyncio.AbstractEventLoop, console: Console, session: PromptSession | None = None):
        self.loop, self.console = loop, console
        from .theme import ensure
        ensure(console)
        self.session = session or PromptSession()
        self.lock = asyncio.Lock()
        self.before = None          # the REPL's: make room (pause the typing line), then give it back
        self.after = None

    def __call__(self, question: str, choices: Choices) -> str:
        """From a worker thread: blocks it until the user answers."""
        return asyncio.run_coroutine_threadsafe(self.ask(question, choices), self.loop).result()

    def text(self, question: str) -> str:
        """From a worker thread: a line of text from the user ("" on Ctrl+C or Ctrl+D)."""
        return asyncio.run_coroutine_threadsafe(self.ask_text(question), self.loop).result()

    async def _room(self) -> None:
        if self.before is not None:
            await self.before()

    def _done(self) -> None:
        if self.after is not None:
            self.after()

    async def ask_text(self, question: str) -> str:
        async with self.lock:
            await self._room()
            try:
                return (await self.session.prompt_async(f"  {question} ")).strip()
            except (KeyboardInterrupt, EOFError):
                return ""
            finally:
                self._done()

    async def ask(self, question: str, choices: Choices) -> str:
        async with self.lock:                     # one question at a time
            await self._room()
            try:
                return await self._choose(question, choices)
            finally:
                self._done()

    async def _choose(self, question: str, choices: Choices) -> str:
        self.console.print(f"? {question}", highlight=False, markup=False, style="warn")
        for i, (_, label) in enumerate(choices, 1):
            self.console.print(f"  {i}. {label}", highlight=False, markup=False)
        while True:
            try:
                answer = (await self.session.prompt_async(f"  choose 1-{len(choices)}: ")).strip()
            except (KeyboardInterrupt, EOFError):
                return choices[-1][0]
            if answer.isdigit() and 1 <= int(answer) <= len(choices):
                return choices[int(answer) - 1][0]
