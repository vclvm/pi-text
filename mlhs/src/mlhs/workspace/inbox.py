"""The raw files of finished tasks (tasks/<id>/inbox/, moved there by a new task): what they take,
and deleting them when the user says so (/inbox clean). Never automatic, never the current inbox/,
never the lists (tasks/<id>/inbox.md): what the files were, and the queries that made them, stay.
"""

from __future__ import annotations

import datetime as dt
import os
import shutil
from dataclasses import dataclass

from . import layout


@dataclass
class Archived:
    task: str
    path: str
    size: int
    files: int
    when: dt.datetime            # when it was archived (the folder's time)


def _size(path: str) -> tuple[int, int]:
    total = count = 0
    for dirpath, _, files in os.walk(path):
        for f in files:
            try:
                total += os.lstat(os.path.join(dirpath, f)).st_size
                count += 1
            except OSError:
                pass
    return total, count


def current(notes: str) -> tuple[int, int]:
    """(bytes, files) of inbox/ now."""
    return _size(layout.inbox_dir(notes))


def archived(notes: str) -> list[Archived]:
    out = []
    try:
        tasks = sorted(os.listdir(layout.tasks_dir(notes)))
    except FileNotFoundError:
        return []
    for task in tasks:
        path = os.path.join(layout.tasks_dir(notes), task, "inbox")
        if os.path.isdir(path) and not os.path.islink(path):
            size, files = _size(path)
            out.append(Archived(task, path, size, files, dt.datetime.fromtimestamp(os.stat(path).st_mtime)))
    return out


def select(items: list[Archived], what: str, now: dt.datetime | None = None) -> list[Archived] | str:
    """The archived inboxes `what` names: a task id, "older <days>", or "all". A string: why not."""
    what = what.strip()
    if what == "all":
        return items
    if what.startswith("older"):
        days = what[5:].strip()
        if not days.isdigit():
            return "usage: /inbox clean older <days>"
        limit = (now or dt.datetime.now()) - dt.timedelta(days=int(days))
        return [a for a in items if a.when < limit]
    chosen = [a for a in items if a.task == what]
    return chosen or f"no archived inbox of task {what!r} (/inbox lists them)"


def delete(items: list[Archived]) -> int:
    freed = 0
    for a in items:
        freed += a.size
        shutil.rmtree(a.path, ignore_errors=True)
    return freed


def human(size: int) -> str:
    for unit in ("B", "KB", "MB", "GB"):
        if size < 1024 or unit == "GB":
            return f"{size:.0f} {unit}" if unit == "B" else f"{size:.1f} {unit}"
        size /= 1024
    return f"{size} B"
