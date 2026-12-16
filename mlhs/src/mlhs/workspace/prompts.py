"""What the user sent, kept in the notes:
  .context/prompt.txt                             the prompt being worked on, written when submitted
  .context/archive/<ts>_prompt.txt                where it moves when the run is over
  .context/archive/<ts>_prompt_unfinished.txt     the same for a run stopped, failed or killed
A prompt.txt found at the next prompt belongs to a process that died: it is filed as unfinished.
"""

from __future__ import annotations

import datetime as dt
import os

from . import layout
from .tasks import stamp, write_atomic


def _archive(notes: str, at: dt.datetime, finished: bool) -> str:
    name = f"{stamp(at)}_prompt{'' if finished else '_unfinished'}"
    path = os.path.join(layout.archive_dir(notes), f"{name}.txt")
    n = 2
    while os.path.exists(path):
        path = os.path.join(layout.archive_dir(notes), f"{name}-{n}.txt")
        n += 1
    return path


class PromptLog:
    def __init__(self, notes: str):
        self.notes = notes
        self.text = ""
        self.at = dt.datetime.now()

    def submit(self, prompt: str) -> None:
        if self.text:
            self.finish(False)
        self._adopt()
        self.at = dt.datetime.now()
        self.text = f"{prompt}\n"
        write_atomic(layout.prompt_path(self.notes), self.text)

    def finish(self, finished: bool) -> None:
        if not self.text:
            return
        write_atomic(_archive(self.notes, self.at, finished), self.text)
        try:
            with open(layout.prompt_path(self.notes), encoding="utf-8") as f:
                current = f.read()
        except FileNotFoundError:
            current = ""
        if current == self.text:
            os.remove(layout.prompt_path(self.notes))
        self.text = ""

    def _adopt(self) -> None:
        path = layout.prompt_path(self.notes)
        try:
            at = dt.datetime.fromtimestamp(os.stat(path).st_mtime)
        except FileNotFoundError:
            return
        to = _archive(self.notes, at, False)
        os.makedirs(os.path.dirname(to), exist_ok=True)
        os.rename(path, to)
