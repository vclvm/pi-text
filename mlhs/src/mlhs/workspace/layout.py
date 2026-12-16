"""Where everything lives in a project's notes folder (other tools may share it: the files and their
formats are the contract).

  current-task.md        the user: the current task
  inbox/                 the user, for the agent: logs, dumps, query results of the current task;
                         moved to tasks/<id>/inbox/ when a new task starts
  sources/               the user, for the agent: what outlives tasks (OML exports, schema dumps)
  docs/                  the project's documentation (/document): outlives tasks
  tasks/<task id>/       the agent's reports for a task, and task.md once a new task replaced it
  .context/AGENTS.md     the project's rules
  .context/memory.md     the project's memory, .context/memory/<topic>.md its topics
  .context/progress.md   the progress of the current task
  .context/prompt.txt    the prompt being worked on
  .context/scratch/      the agent's working notes
  .context/archive/      the progress of earlier tasks, and the prompts
  .context/state/        memory state, sessions, versions, the task's id, the lock
"""

from __future__ import annotations

import os

CONTEXT = ".context"


def task_path(notes: str) -> str: return os.path.join(notes, "current-task.md")
def inbox_dir(notes: str) -> str: return os.path.join(notes, "inbox")
def sources_dir(notes: str) -> str: return os.path.join(notes, "sources")
def tasks_dir(notes: str) -> str: return os.path.join(notes, "tasks")
def docs_dir(notes: str) -> str: return os.path.join(notes, "docs")
def task_dir(notes: str, task_id: str) -> str: return os.path.join(notes, "tasks", task_id)
def context_dir(notes: str) -> str: return os.path.join(notes, CONTEXT)
def rules_path(notes: str) -> str: return os.path.join(notes, CONTEXT, "AGENTS.md")
def memory_path(notes: str) -> str: return os.path.join(notes, CONTEXT, "memory.md")
def topics_dir(notes: str) -> str: return os.path.join(notes, CONTEXT, "memory")
def progress_path(notes: str) -> str: return os.path.join(notes, CONTEXT, "progress.md")
def prompt_path(notes: str) -> str: return os.path.join(notes, CONTEXT, "prompt.txt")
def scratch_dir(notes: str) -> str: return os.path.join(notes, CONTEXT, "scratch")
def archive_dir(notes: str) -> str: return os.path.join(notes, CONTEXT, "archive")
def state_dir(notes: str) -> str: return os.path.join(notes, CONTEXT, "state")


def task_id(notes: str) -> str:
    """The current task's id (/task new writes it); "initial" before the first."""
    try:
        with open(os.path.join(state_dir(notes), "task-id"), encoding="utf-8") as f:
            return f.read().strip() or "initial"
    except FileNotFoundError:
        return "initial"
