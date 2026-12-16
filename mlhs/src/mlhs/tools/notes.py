"""Writing into the notes folder: write and edit. Paths relative to the notes folder or absolute in it;
only tasks/, docs/ and .context/scratch/ (access.WRITABLE)."""

from __future__ import annotations

from . import Context, Tool, schema

MAX_WRITE = 400_000


def write(args: dict, ctx: Context) -> str:
    content = args.get("content")
    if not isinstance(content, str):
        return "Error: content must be a string"
    if len(content) > MAX_WRITE:
        return f"Error: {len(content)} characters is too much for one file; split it"
    existed = ctx.areas.read_note(args.get("path", "")) is not None
    path = ctx.areas.write_note(args.get("path", ""), content)
    return f"{'Rewrote' if existed else 'Created'} {path} ({len(content.splitlines())} lines)"


def edit(args: dict, ctx: Context) -> str:
    old, new = args.get("old_text"), args.get("new_text")
    if not isinstance(old, str) or not old or not isinstance(new, str):
        return "Error: old_text (non-empty) and new_text are required"
    text = ctx.areas.read_note(args.get("path", ""))
    if text is None:
        return f"Error: {args.get('path')} does not exist; create it with write"
    count = text.count(old)
    if count == 0:
        return "Error: old_text is not in the file; read it again and copy the text exactly"
    if count > 1 and not args.get("replace_all"):
        return f"Error: old_text occurs {count} times; add surrounding text to make it unique, or replace_all"
    text = text.replace(old, new) if args.get("replace_all") else text.replace(old, new, 1)
    path = ctx.areas.write_note(args.get("path", ""), text)
    return f"Edited {path} ({count if args.get('replace_all') else 1} replacement)"


def tools() -> list[Tool]:
    path = {"type": "string", "description": "Relative to the notes folder (tasks/…, docs/…, .context/scratch/…) "
                                             "or absolute in it"}
    return [
        Tool("write", "Create or overwrite a file in the notes folder: reports in the task's folder, "
             "docs/, your own notes in .context/scratch/. Never in the repository.",
             schema({"path": path, "content": {"type": "string"}}, ["path", "content"]),
             write, lambda a: f"write {a.get('path')}"),
        Tool("edit", "Replace exact text in a file of the notes folder (one section of a report at a time).",
             schema({"path": path, "old_text": {"type": "string"}, "new_text": {"type": "string"},
                     "replace_all": {"type": "boolean"}}, ["path", "old_text", "new_text"]),
             edit, lambda a: f"edit {a.get('path')}"),
    ]
