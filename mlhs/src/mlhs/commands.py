"""Prompt commands (/design, /investigate, /review, /document): Markdown files with a front matter
(description, argument-hint) whose text becomes the prompt. The template syntax for the
arguments: $@ or $ARGUMENTS (all of them), ${@:-default} (them, or the default when there are none).

The built-in ones are in prompts/commands/; files in ~/.mlhs/commands/ add commands or replace a
built-in one of the same name.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from importlib import resources
from pathlib import Path

import yaml

_FRONT = re.compile(r"\A---\n(.*?)\n---\n", re.S)
_DEFAULT = re.compile(r"\$\{@:-(.*?)\}", re.S)
NAME = re.compile(r"^[a-z][a-z0-9-]*$")


@dataclass
class Command:
    name: str
    description: str
    hint: str
    body: str
    case: bool = False           # front matter "case: required": the first reply must open the case

    def expand(self, args: str) -> str:
        args = args.strip()
        text = _DEFAULT.sub(lambda m: args or m.group(1), self.body)
        return text.replace("$ARGUMENTS", args).replace("$@", args).strip()


def parse(name: str, text: str) -> Command:
    meta: dict = {}
    m = _FRONT.match(text)
    if m:
        try:
            meta = yaml.safe_load(m.group(1)) or {}
        except yaml.YAMLError:
            meta = {}
        text = text[m.end():]
    return Command(name, str(meta.get("description") or ""), str(meta.get("argument-hint") or ""), text,
                   str(meta.get("case") or "").lower() == "required")


def load_commands(extra: Path | None = None) -> dict[str, Command]:
    found: dict[str, Command] = {}
    builtin = resources.files("mlhs").joinpath("prompts/commands")
    for entry in sorted(builtin.iterdir(), key=lambda e: e.name):
        if entry.name.endswith(".md"):
            found[entry.name[:-3]] = parse(entry.name[:-3], entry.read_text(encoding="utf-8"))
    if extra and extra.is_dir():
        for path in sorted(extra.glob("*.md")):
            if NAME.match(path.stem):
                found[path.stem] = parse(path.stem, path.read_text(encoding="utf-8"))
    return found


def split(line: str) -> tuple[str, str] | None:
    """("design", "the rest") for "/design the rest"; None if the line isn't a command."""
    m = re.match(r"^/([a-z][a-z0-9-]*)(?:\s+(.*))?$", line.strip(), re.S)
    return (m.group(1), m.group(2) or "") if m else None


def template(name: str) -> str | None:
    try:
        return resources.files("mlhs").joinpath(f"templates/{name}").read_text(encoding="utf-8")
    except FileNotFoundError:
        return None
