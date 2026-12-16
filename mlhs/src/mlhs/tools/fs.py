"""Reading the project and its notes: read, ls, find, grep. Every path goes through Areas.resolve.

find and grep use ripgrep when it is installed (fast, honours .gitignore, never follows links) and a
slower walk in Python otherwise. Neither ever follows a link into a folder.
"""

from __future__ import annotations

import fnmatch
import os
import re
import shutil
import subprocess

from . import Context, Tool, schema

MAX_LINES = 2000          # lines one read returns
MAX_CHARS = 60_000        # characters one result returns
MAX_LINE = 2000           # a longer line is cut
MAX_ENTRIES = 500         # ls
MAX_FILES = 300           # find
MAX_MATCHES = 200         # grep lines
SKIP_DIRS = {".git", "node_modules", "target", "build", "dist", "out", ".idea", ".gradle", "__pycache__",
             ".venv", "venv", ".mypy_cache", ".pytest_cache"}


def _cut(text: str, limit: int = MAX_CHARS, hint: str = "") -> str:
    if len(text) <= limit:
        return text
    return text[:limit] + f"\n… cut at {limit} characters{hint}"


def _binary(path: str) -> bool:
    with open(path, "rb") as f:
        return b"\0" in f.read(8192)


# ---------------------------------------------------------------------------- finding the path

NOTES_TOP = ("tasks", "docs", "inbox", "sources", ".context", "current-task.md")


def top_level(root: str, limit: int = 40) -> str:
    try:
        names = sorted((e.name + ("/" if e.is_dir() else "")) for e in os.scandir(root)
                       if not e.name.startswith(".") or e.name in (".context",))
    except OSError:
        return "?"
    return ", ".join(names[:limit]) + (f" and {len(names) - limit} more" if len(names) > limit else "")


def where(ctx: Context) -> str:
    """The hint that goes with a path that isn't there."""
    a = ctx.areas
    return (f"Paths are relative to the project {a.project} (its top level: {top_level(a.project)}). "
            f"The notes are at {a.notes} ({top_level(a.notes)}): give their files by absolute path, or "
            "as tasks/…, docs/…, inbox/…, sources/…. Look with ls or find before guessing a name.")


def locate(ctx: Context, path: str) -> str:
    """The real path to read: in the project; a relative path the project doesn't have but the notes do
    (tasks/…, docs/…) is the notes' file. Raises FileNotFoundError, with where things are, if neither."""
    real = ctx.areas.resolve(path or ".")
    if os.path.exists(real):
        return real
    if path and not os.path.isabs(path):
        other = ctx.areas.resolve(os.path.join(ctx.areas.notes, path))
        if os.path.exists(other):
            return other
    raise FileNotFoundError(f"{path} doesn't exist. {where(ctx)}")


# ---------------------------------------------------------------------------- read

def read(args: dict, ctx: Context) -> str:
    real = locate(ctx, args.get("path", ""))
    shown = ctx.areas.display(real)
    if os.path.isdir(real):
        return f"Error: {shown} is a folder; use ls"
    if _binary(real):
        return f"Error: {shown} is a binary file ({os.path.getsize(real)} bytes)"
    offset = max(1, int(args.get("offset") or 1))
    limit = max(1, min(int(args.get("limit") or MAX_LINES), MAX_LINES))
    out, size, total, last = [], 0, 0, offset - 1
    with open(real, encoding="utf-8", errors="replace") as f:
        for n, line in enumerate(f, 1):
            total = n
            if n < offset or n >= offset + limit or size > MAX_CHARS:
                continue
            line = line.rstrip("\n")
            if len(line) > MAX_LINE:
                line = line[:MAX_LINE] + f"… ({len(line)} characters)"
            out.append(f"{n:>6}\t{line}")
            size += len(line) + 8
            last = n
    if total == 0:
        return f"{shown} is empty"
    if offset > total:
        return f"Error: {shown} has {total} lines; offset {offset} is past the end"
    head = f"{shown}: lines {offset}-{last} of {total}"
    if last < total:
        head += f" (more: offset={last + 1})"
    return head + "\n" + "\n".join(out)


# ---------------------------------------------------------------------------- ls

def ls(args: dict, ctx: Context) -> str:
    real = locate(ctx, args.get("path") or ".")
    shown = ctx.areas.display(real)
    if not os.path.isdir(real):
        return f"Error: {shown} is a file, not a folder: read it"
    entries = []
    with os.scandir(real) as it:
        for e in it:
            if e.is_symlink():
                entries.append(f"{e.name}@")
            elif e.is_dir(follow_symlinks=False):
                entries.append(f"{e.name}/")
            else:
                entries.append(e.name)
    entries.sort(key=str.lower)
    more = len(entries) - MAX_ENTRIES
    body = "\n".join(entries[:MAX_ENTRIES]) or "(empty)"
    return f"{shown}/\n{body}" + (f"\n… and {more} more" if more > 0 else "")


# ---------------------------------------------------------------------------- find, grep

def _rg() -> str | None:
    return shutil.which("rg")


def _walk(root: str):
    """Files below root, no links followed, heavy folders skipped."""
    if os.path.isfile(root):
        yield root
        return
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        dirnames[:] = sorted(d for d in dirnames if d not in SKIP_DIRS)
        for name in sorted(filenames):
            path = os.path.join(dirpath, name)
            if not os.path.islink(path):
                yield path


def _match_glob(rel: str, pattern: str) -> bool:
    if "/" not in pattern:
        return fnmatch.fnmatch(os.path.basename(rel), pattern)
    return fnmatch.fnmatch(rel, pattern) or fnmatch.fnmatch(rel, pattern.removeprefix("**/"))


def _show(ctx: Context, path: str) -> str:
    return ctx.areas.display(path)


def find(args: dict, ctx: Context) -> str:
    pattern = str(args.get("pattern") or "*")
    real = locate(ctx, args.get("path") or ".")
    files: list[str] = []
    rg = _rg()
    if rg:
        cmd = [rg, "--no-config", "--files", "--hidden", "-g", "!.git", "-g", pattern, "--", real]
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
        files = sorted(p.stdout.splitlines())
    else:
        for path in _walk(real):
            if _match_glob(os.path.relpath(path, real), pattern):
                files.append(path)
    if not files:
        return f"No files match {pattern} in {_show(ctx, real)}"
    shown = [_show(ctx, f) for f in files[:MAX_FILES]]
    more = len(files) - MAX_FILES
    return "\n".join(shown) + (f"\n… and {more} more; narrow the pattern or the path" if more > 0 else "")


def grep(args: dict, ctx: Context) -> str:
    pattern = args.get("pattern")
    if not isinstance(pattern, str) or not pattern:
        return "Error: pattern is required"
    real = locate(ctx, args.get("path") or ".")
    glob = args.get("glob")
    ignore_case = bool(args.get("ignore_case"))
    context = max(0, min(int(args.get("context") or 0), 5))
    limit = max(1, min(int(args.get("limit") or MAX_MATCHES), MAX_MATCHES))
    try:
        rx = re.compile(pattern, re.I if ignore_case else 0)
    except re.error as e:
        return f"Error: bad regular expression: {e}"
    lines: list[str] = []
    rg = _rg()
    if rg:
        cmd = [rg, "--no-config", "-n", "--no-heading", "--color=never", "--hidden", "-g", "!.git",
               "--max-columns", "400", "--max-columns-preview", "-m", str(limit)]
        if ignore_case:
            cmd.append("-i")
        if context:
            cmd += ["-C", str(context)]
        if glob:
            cmd += ["-g", str(glob)]
        cmd += ["-e", pattern, "--", real]
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=120)
        if p.returncode == 2 and not p.stdout:
            return f"Error: {p.stderr.strip()[:500]}"
        prefix = ctx.areas.project + os.sep
        for line in p.stdout.splitlines():
            lines.append(line[len(prefix):] if line.startswith(prefix) else line)
            if len(lines) > limit * (1 + 2 * context):
                break
    else:
        for path in _walk(real):
            rel = os.path.relpath(path, real)
            if glob and not _match_glob(rel, str(glob)):
                continue
            try:
                if _binary(path):
                    continue
                with open(path, encoding="utf-8", errors="replace") as f:
                    text = f.read().splitlines()
            except OSError:
                continue
            shown = _show(ctx, path)
            for i, line in enumerate(text):
                if rx.search(line):
                    for j in range(max(0, i - context), min(len(text), i + context + 1)):
                        sep = ":" if j == i else "-"
                        lines.append(f"{shown}{sep}{j + 1}{sep}{text[j][:400]}")
                    if len(lines) >= limit * (1 + 2 * context):
                        break
            if len(lines) >= limit * (1 + 2 * context):
                break
    if not lines:
        return f"No matches for {pattern!r} in {_show(ctx, real)}"
    return _cut("\n".join(lines), hint="; narrow the pattern, path or glob")


# ---------------------------------------------------------------------------- definitions

def tools() -> list[Tool]:
    path = {"type": "string", "description": "Relative to the project, or an absolute path in the project or its notes"}
    return [
        Tool("read", "Read a text file with line numbers. Locate first (grep, find), then read only the part "
             "you need with offset/limit.",
             schema({"path": path,
                     "offset": {"type": "integer", "description": "First line, from 1"},
                     "limit": {"type": "integer", "description": f"Number of lines, at most {MAX_LINES}"}},
                    ["path"]),
             read, lambda a: f"read {a.get('path')}" + (f":{a['offset']}" if a.get("offset") else "")),
        Tool("ls", "List a folder (folders end with /, links with @).",
             schema({"path": path}), ls, lambda a: f"ls {a.get('path') or '.'}"),
        Tool("find", "Find files by glob (e.g. *.yaml or src/**/*Service.java), below a folder.",
             schema({"pattern": {"type": "string"}, "path": path}, ["pattern"]),
             find, lambda a: f"find {a.get('pattern')} in {a.get('path') or '.'}"),
        Tool("grep", "Search file contents with a regular expression. Returns path:line:text.",
             schema({"pattern": {"type": "string", "description": "Regular expression"},
                     "path": path,
                     "glob": {"type": "string", "description": "Only files matching this glob, e.g. *.java"},
                     "ignore_case": {"type": "boolean"},
                     "context": {"type": "integer", "description": "Lines around each match, at most 5"},
                     "limit": {"type": "integer", "description": f"Most matches, at most {MAX_MATCHES}"}},
                    ["pattern"]),
             grep, lambda a: f"grep {a.get('pattern')!r} in {a.get('path') or '.'}"),
    ]
