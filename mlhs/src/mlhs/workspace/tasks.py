"""The current task and its end.

new_task: the task's text goes to tasks/<old id>/task.md, its progress to
.context/archive/<ts>_progress.md, the files of inbox/ to tasks/<old id>/inbox/ with a list of them
(tasks/<old id>/inbox.md: name, size, SHA-256), the task gets a new id (.context/state/task-id,
tasks.tsv), and the template becomes the new current-task.md. The memory stays. inbox/ belongs to
the task: the next one starts with an empty one (`keep` names files that stay). Nothing is deleted
here: /inbox clean does that, when asked. It takes the memory's lock
(.context/state/merge.lock, a folder): None when a memory update holds it.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import os
import shutil
import time
from contextlib import contextmanager

from . import layout
from .text import load

LOCK_STALE_SECONDS = 15 * 60


def stamp(at: dt.datetime | None = None) -> str:
    return (at or dt.datetime.now()).strftime("%Y-%m-%d_%H-%M-%S")


def write_atomic(path: str, data: str) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = f"{path}.{os.getpid()}.tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(data)
    os.replace(tmp, path)


@contextmanager
def lock(notes: str):
    """Yields True with the lock held, False when someone else holds it."""
    path = os.path.join(layout.state_dir(notes), "merge.lock")
    os.makedirs(layout.state_dir(notes), exist_ok=True)
    try:
        if time.time() - os.stat(path).st_mtime > LOCK_STALE_SECONDS:
            shutil.rmtree(path, ignore_errors=True)
    except FileNotFoundError:
        pass
    try:
        os.mkdir(path)
    except FileExistsError:
        yield False
        return
    try:
        yield True
    finally:
        shutil.rmtree(path, ignore_errors=True)


def _free(path: str, make) -> str:
    n = 2
    while os.path.exists(path):
        path = make(n)
        n += 1
    return path


IGNORED = {".DS_Store"}


def sha256(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def manifest_line(path: str, name: str) -> str:
    """One line of tasks/<id>/inbox.md."""
    if os.path.isdir(path) and not os.path.islink(path):
        count = sum(len(files) for _, _, files in os.walk(path))
        return f"- {name}/ — folder, {count} files"
    return f"- {name} — {os.path.getsize(path)} bytes, sha256 {sha256(path)[:16]}"


def archive_inbox(notes: str, task: str, keep: tuple[str, ...] = (), now: dt.datetime | None = None) -> list[str]:
    """Move the files of inbox/ to tasks/<task>/inbox/ and list them in tasks/<task>/inbox.md.
    Returns the names moved."""
    inbox = layout.inbox_dir(notes)
    try:
        names = sorted(n for n in os.listdir(inbox) if n not in IGNORED and n not in keep)
    except FileNotFoundError:
        return []
    if not names:
        return []
    dest = os.path.join(layout.task_dir(notes, task), "inbox")
    os.makedirs(dest, exist_ok=True)
    lines = []
    for name in names:
        src = os.path.join(inbox, name)
        to = _free(os.path.join(dest, name), lambda k: os.path.join(dest, f"{name}-{k}"))
        lines.append(manifest_line(src, os.path.basename(to)))
        os.rename(src, to)
    listing = os.path.join(layout.task_dir(notes, task), "inbox.md")
    head = "" if os.path.exists(listing) else f"# Inbox of task {task}\n"
    with open(listing, "a", encoding="utf-8") as f:
        f.write(f"{head}\nMoved here from inbox/ on {(now or dt.datetime.now()).strftime('%Y-%m-%d %H:%M:%S')} "
                "(a new task started):\n\n" + "\n".join(lines) + "\n")
    return names


def append_queries(notes: str, task: str, queries: list[dict]) -> None:
    """The queries the user ran for a task (request_data), into tasks/<task>/inbox.md: the results may be
    deleted one day, the queries stay and can be run again."""
    listing = os.path.join(layout.task_dir(notes, task), "inbox.md")
    os.makedirs(os.path.dirname(listing), exist_ok=True)
    head = "" if os.path.exists(listing) else f"# Inbox of task {task}\n"
    lines = [f"{head}\n## Queries asked of the user\n"]
    for q in queries:
        lines += [f"\n- {q['id']} ({q.get('status', 'asked')}{', result: ' + q['file'] if q.get('file') else ''}): "
                  f"{q['why']}\n", "\n  ```sql\n", *(f"  {l}\n" for l in q["sql"].splitlines()), "  ```\n"]
    with open(listing, "a", encoding="utf-8") as f:
        f.write("".join(lines))


def new_task(notes: str, template: str | None, now: dt.datetime | None = None,
             keep: tuple[str, ...] = ()) -> dict | None:
    """{"archived": path or None, "progress": path or None, "inbox": names moved, "id": the new id};
    None if locked."""
    with lock(notes) as held:
        if not held:
            return None
        archive, old = layout.archive_dir(notes), layout.task_id(notes)
        base = stamp(now)
        ts, n = base, 1
        while os.path.exists(layout.task_dir(notes, ts)) or os.path.exists(os.path.join(archive, f"{ts}_progress.md")):
            ts = f"{base}-{n}"
            n += 1
        for d in (layout.inbox_dir(notes), archive, layout.scratch_dir(notes), layout.task_dir(notes, old),
                  layout.task_dir(notes, ts)):
            os.makedirs(d, exist_ok=True)
        out: dict = {"archived": None, "progress": None, "id": ts, "inbox": []}
        task = layout.task_path(notes)
        if os.path.exists(task):
            to = _free(os.path.join(layout.task_dir(notes, old), "task.md"),
                       lambda k: os.path.join(layout.task_dir(notes, old), f"task-{k}.md"))
            os.rename(task, to)
            out["archived"] = to
        if os.path.exists(layout.progress_path(notes)):
            out["progress"] = os.path.join(archive, f"{ts}_progress.md")
            os.rename(layout.progress_path(notes), out["progress"])
        out["inbox"] = archive_inbox(notes, old, keep, now)
        with open(os.path.join(layout.state_dir(notes), "tasks.tsv"), "a", encoding="utf-8") as f:
            f.write(f"{old}\t{ts}\n")
        write_atomic(os.path.join(layout.state_dir(notes), "task-id"), f"{ts}\n")
        if template is not None:
            with open(task, "w", encoding="utf-8") as f:
                f.write(template)
        return out


def status(notes: str) -> str:
    task = layout.task_path(notes)
    if not os.path.exists(task):
        state = "no current task (/task new)"
    elif load(task):
        state = f"current task: {task}"
    else:
        state = f"current task not written yet: {task}"
    progress = layout.progress_path(notes)
    return (f"notes: {notes}; {state}; reports: {layout.task_dir(notes, layout.task_id(notes))}/"
            + (f"; progress: {progress}" if os.path.exists(progress) else ""))
