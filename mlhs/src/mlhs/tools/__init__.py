"""Tools the agent can call. Each is a name, a description, a JSON schema and a function that gets the
arguments and a context and returns text for the model. A tool never raises for a problem the model
can fix (a wrong path, nothing found): it returns the problem as its result, starting with "Error:".
"""

from __future__ import annotations

import subprocess
from dataclasses import dataclass, field
from typing import Any, Callable

from ..access import AccessError, Areas


@dataclass
class Context:
    areas: Areas
    task_dir: str = ""           # tasks/<id>, relative to the notes folder
    extra: dict = field(default_factory=dict)


@dataclass
class Tool:
    name: str
    description: str
    parameters: dict
    run: Callable[[dict, Context], str]
    summary: Callable[[dict], str] | None = None   # one line for the UI: what the call does

    def spec(self) -> dict:
        """The OpenAI function definition the bridge turns into the text protocol."""
        return {"type": "function",
                "function": {"name": self.name, "description": self.description, "parameters": self.parameters}}

    def call(self, args: Any, ctx: Context) -> str:
        if not isinstance(args, dict):
            return f"Error: the arguments of {self.name} must be an object"
        try:
            return self.run(args, ctx)
        except AccessError as e:
            return f"Error: {e}"
        except subprocess.TimeoutExpired:
            return f"Error: {self.name} took too long; narrow it (a path, a smaller range)"
        except Exception as e:  # a tool's failure is the model's information, never the end of the run
            known = type(e).__name__ in ("GitError", "ServiceError", "WebError") or isinstance(e, (OSError, ValueError))
            return f"Error: {e}" if known else f"Error: {type(e).__name__}: {e}"

    def describe(self, args: dict) -> str:
        if self.summary:
            try:
                return self.summary(args)
            except Exception:
                pass
        return f"{self.name} {args}"


def schema(properties: dict, required: list[str] | None = None) -> dict:
    return {"type": "object", "properties": properties, "required": required or [],
            "additionalProperties": False}


class Registry:
    def __init__(self, tools: list[Tool]):
        self.tools = {t.name: t for t in tools}

    def specs(self) -> list[dict]:
        return [t.spec() for t in self.tools.values()]

    def call(self, name: str, args: Any, ctx: Context) -> str:
        tool = self.tools.get(name)
        if tool is None:
            return f"Error: there is no tool {name!r}; the tools are: {', '.join(self.tools)}"
        return tool.call(args, ctx)

    def describe(self, name: str, args: Any) -> str:
        tool = self.tools.get(name)
        return tool.describe(args) if tool and isinstance(args, dict) else f"{name} {args}"
