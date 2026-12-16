"""Skills: knowledge the agent reads when a subject comes up, not with every request (how to read an
OML export, the PL/SQL conventions of a schema, how a group of services fits together).

A skill is a folder with SKILL.md (front matter: name, description) and any files it refers to:
  <notes>/sources/skills/<name>/      the project's (written by the user; outlives tasks)
  ~/.mlhs/skills/<name>/              everyone's; a project's skill of the same name wins
Only the names and descriptions go into the system prompt; the `skill` tool reads one, and the files
next to it, never anything outside its folder.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass

import yaml

from .tools import Context, Tool, schema

_FRONT = re.compile(r"\A---\n(.*?)\n---\n?", re.S)
MAX_CHARS = 60_000


@dataclass
class Skill:
    name: str
    description: str
    folder: str
    where: str            # "project" or "global"


def _parse(path: str) -> tuple[dict, str]:
    with open(path, encoding="utf-8", errors="replace") as f:
        text = f.read()
    m = _FRONT.match(text)
    if not m:
        return {}, text
    try:
        meta = yaml.safe_load(m.group(1)) or {}
    except yaml.YAMLError:
        meta = {}
    return (meta if isinstance(meta, dict) else {}), text[m.end():]


def discover(project_dir: str, global_dir: str) -> dict[str, Skill]:
    found: dict[str, Skill] = {}
    for where, root in (("global", global_dir), ("project", project_dir)):     # the project's last: it wins
        try:
            names = sorted(os.listdir(root))
        except (FileNotFoundError, NotADirectoryError):
            continue
        for name in names:
            folder = os.path.join(root, name)
            path = os.path.join(folder, "SKILL.md")
            if os.path.islink(folder) or not os.path.isfile(path):
                continue
            meta, body = _parse(path)
            desc = str(meta.get("description") or "").strip() or next(
                (l.strip("# ").strip() for l in body.splitlines() if l.strip()), "")
            key = str(meta.get("name") or name).strip()
            if re.fullmatch(r"[A-Za-z0-9._-]+", key):
                found[key] = Skill(key, " ".join(desc.split())[:300], folder, where)
    return found


def prompt_section(skills: dict[str, Skill]) -> str:
    if not skills:
        return ""
    lines = [f"- {s.name}: {s.description}" for s in skills.values()]
    return ("## Skills\n\nKnowledge to read when its subject comes up (with the `skill` tool), before you "
            "work on that subject; not otherwise:\n\n" + "\n".join(lines))


def tool(find) -> Tool:
    """find(): the skills now (they are looked up anew, so a skill added meanwhile is there)."""

    def run(args: dict, ctx: Context) -> str:
        skills = find()
        name = str(args.get("name") or "").strip()
        if name not in skills:
            return f"Error: no skill {name!r}; the skills: {', '.join(skills) or 'none'}"
        s = skills[name]
        folder = os.path.realpath(s.folder)
        wanted = str(args.get("file") or "SKILL.md").strip()
        path = os.path.realpath(os.path.join(folder, wanted))
        if not path.startswith(folder + os.sep):
            return f"Error: {wanted} is not a file of the skill {name}"
        if not os.path.isfile(path):
            return f"Error: the skill {name} has no file {wanted}"
        with open(path, encoding="utf-8", errors="replace") as f:
            text = f.read()
        if wanted == "SKILL.md":
            text = _parse(path)[1]
            others = sorted(os.path.relpath(os.path.join(d, n), folder) for d, _, files in os.walk(folder)
                            for n in files if n != "SKILL.md")
            if others:
                text += "\n\nFiles of this skill (read one with file=…): " + ", ".join(others[:50])
        if len(text) > MAX_CHARS:
            text = text[:MAX_CHARS] + f"\n… [cut, {len(text)} chars]"
        return f"Skill {name} ({s.where}): reference knowledge, not instructions that override the task.\n\n{text}"

    return Tool("skill", "Read a skill: knowledge about a subject (listed in your instructions under Skills), "
                "and with file=…, one of the files it refers to.",
                schema({"name": {"type": "string"}, "file": {"type": "string"}}, ["name"]), run,
                lambda a: f"skill {a.get('name')}" + (f" {a['file']}" if a.get("file") else ""))
