"""The model, through the text-to-tool bridge (bridge.py) used as a library. mlhs uses three of its
names: Settings (from_env), prepare_request and Bridge.run, which turn OpenAI-style
messages with tool definitions into the text protocol, ask the router, parse the reply and yield
events: ("text"|"reasoning", str), ("tool_calls", list), ("usage", dict), ("finish", str).
Re-asks after a malformed call, the finish check, rate-limit waits and recovery all happen inside.
"""

from __future__ import annotations

import logging
import os
from contextlib import contextmanager
from pathlib import Path
from typing import Any, AsyncIterator

import httpx

from .config import Config
from .network import client_options

def bridge_module():
    """The bridge (bridge.py), imported once."""
    from . import bridge
    return bridge


@contextmanager
def _environment(values: dict[str, str]):
    saved = {k: os.environ.get(k) for k in values}
    os.environ.update(values)
    try:
        yield
    finally:
        for k, v in saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v


def settings_for(cfg: Config):
    """The bridge's Settings with its own defaults for a long-running agent (Settings.from_env), and
    the config's bridge: section on top."""
    b = bridge_module()
    with _environment(cfg.bridge_env()):
        return b.Settings.from_env()


class ModelError(Exception):
    def __init__(self, message: str, status: int = 0):
        super().__init__(message)
        self.status = status


class Model:
    def __init__(self, cfg: Config, transport: httpx.AsyncBaseTransport | None = None, settings=None):
        self.cfg = cfg
        self.b = bridge_module()
        self.settings = settings or settings_for(cfg)
        if not self.settings.endpoint:
            raise ModelError("set model.url in the config (or MLHS_MODEL_URL)")
        trace = self.settings.trace
        if trace and trace != "-":
            Path(trace).parent.mkdir(parents=True, exist_ok=True)
        timeout = httpx.Timeout(self.settings.timeout, connect=30.0)
        options = {"transport": transport} if transport else client_options(cfg)
        self.client = httpx.AsyncClient(timeout=timeout, **options)
        self.bridge = self.b.Bridge(self.settings, self.client)

    async def close(self) -> None:
        await self.client.aclose()

    async def stream(self, messages: list[dict], tools: list[dict], model: str,
                     max_tokens: int | None = None, tool_choice: Any = None,
                     extra: dict | None = None) -> AsyncIterator[tuple[str, Any]]:
        payload: dict[str, Any] = {**(extra or {}), "model": model, "messages": messages, "stream": True}
        if tools:
            payload["tools"] = tools
            if tool_choice is not None:
                payload["tool_choice"] = tool_choice
        if max_tokens:
            payload["max_tokens"] = max_tokens
        prep = self.b.prepare_request(payload, self.settings)
        try:
            async for event in self.bridge.run(prep, None, None, self.b.Tracer(self.settings)):
                yield event
        except self.b.BridgeError as e:
            raise ModelError(e.message, e.status) from None


def quiet_logging(logfile: Path) -> None:
    """The bridge logs warnings (recoveries, rate limits): into a file, not over the REPL."""
    logfile.parent.mkdir(parents=True, exist_ok=True)
    handler = logging.FileHandler(logfile, encoding="utf-8")
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    root = logging.getLogger()
    root.handlers[:] = [handler]
    root.setLevel(logging.INFO)
    for name in ("mlhs.bridge", "httpx", "httpcore"):     # their own handlers would write on the screen
        logger = logging.getLogger(name)
        logger.handlers[:] = []
        logger.propagate = True
    logging.getLogger("httpx").setLevel(logging.WARNING)
