"""The security boundary: which paths the agent may read and which it may write.

The agent has no shell and no way to run code; every file it touches goes through a tool, and every
tool resolves its paths here. Two areas, fixed when mlhs starts and never chosen by the model:

  project  the folder mlhs runs in (nested repositories included): read only
  notes    the project's folder of the workspace (~/mlhs_workspace/<project>): read; write only
           below WRITABLE (reports, docs, the agent's scratch). The rest of it (rules, memory, the
           current task, the user's inbox) is the harness's or the user's.

Reading: the path is resolved with realpath (symlinks, `..`) and must land inside an area, so a link
pointing out of the project is refused. Writing: every directory is opened without following links
(O_NOFOLLOW, relative to the previous one), the file is written to a temporary name and renamed
over the target, so a link planted anywhere on the way is never followed.
"""

from __future__ import annotations

import os
import secrets
from dataclasses import dataclass
from pathlib import Path

# Below the notes folder, relative to it: the only places the agent writes.
WRITABLE = ("tasks", "docs", ".context/scratch")


class AccessError(Exception):
    """A path outside what the agent may read or write. The message is shown to the model."""


def _inside(path: str, root: str) -> bool:
    return path == root or path.startswith(root.rstrip(os.sep) + os.sep)


def _clean(path: str) -> str:
    if not isinstance(path, str) or not path.strip():
        raise AccessError("a path is required")
    if "\0" in path:
        raise AccessError("a path must not contain NUL")
    path = path.strip()
    if path.startswith("~"):
        raise AccessError(f"{path}: `~` is not expanded; use the absolute paths named in the prompt")
    return path


@dataclass(frozen=True)
class Areas:
    project: str
    notes: str
    deny: tuple[str, ...] = ()      # never readable, even inside an area: mlhs's own folder and config

    @classmethod
    def create(cls, project: str | Path, notes: str | Path, deny: tuple = ()) -> "Areas":
        p = os.path.realpath(project)
        if not os.path.isdir(p):
            raise ValueError(f"{project} is not a folder")
        os.makedirs(notes, exist_ok=True)
        n = os.path.realpath(notes)
        if _inside(n, p) or _inside(p, n):
            raise ValueError(f"the notes folder {n} and the project {p} must be apart "
                             "(notes inside a repository end up in git)")
        return cls(p, n, tuple(os.path.realpath(os.path.expanduser(d)) for d in deny))

    # ------------------------------------------------------------------ reading

    def resolve(self, path: str) -> str:
        """The real path of `path` (relative = to the project), if the agent may read it."""
        path = _clean(path)
        joined = path if os.path.isabs(path) else os.path.join(self.project, path)
        real = os.path.realpath(joined)
        if any(_inside(real, d) for d in self.deny):
            raise AccessError(f"{path} holds configuration and tokens: not readable")
        if _inside(real, self.project) or _inside(real, self.notes):
            return real
        if real != os.path.normpath(joined):
            raise AccessError(f"{path} leads to {real} (through a link), outside the project and its notes")
        raise AccessError(f"{path} is outside the project ({self.project}) and its notes ({self.notes})")

    def display(self, real: str) -> str:
        """How a resolved path is shown to the model: relative to the project, absolute in the notes."""
        if _inside(real, self.project):
            return os.path.relpath(real, self.project)
        return real

    # ------------------------------------------------------------------ writing

    def writable(self, path: str) -> tuple[str, ...]:
        """The components of `path` below the notes folder (relative = to the notes folder), if the
        agent may write there. Purely lexical: links are dealt with when the file is opened."""
        path = _clean(path)
        if os.path.isabs(path):
            norm = os.path.normpath(path)
            if not _inside(norm, self.notes):
                raise AccessError(f"{path}: you can write only in the notes folder {self.notes}")
            rel = os.path.relpath(norm, self.notes)
        else:
            rel = os.path.normpath(path)
        parts = tuple(p for p in rel.split(os.sep) if p not in ("", "."))
        if not parts or ".." in parts:
            raise AccessError(f"{path}: you can write only in the notes folder {self.notes}")
        rel = "/".join(parts)
        if not any(rel.startswith(w + "/") for w in WRITABLE):
            where = ", ".join(f"{w}/" for w in WRITABLE)
            raise AccessError(f"{path}: in the notes folder you can write only in {where} "
                              "(the rules, memory, current task and inbox are not yours to change)")
        return parts

    def _open_dir(self, parts: tuple[str, ...], create: bool) -> int:
        """A descriptor of the directory notes/<parts>, every step opened without following links."""
        fd = os.open(self.notes, os.O_RDONLY | os.O_DIRECTORY)
        try:
            for name in parts:
                if create:
                    try:
                        os.mkdir(name, 0o755, dir_fd=fd)
                    except FileExistsError:
                        pass
                try:
                    nxt = os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
                except FileNotFoundError:
                    raise
                except OSError:  # ELOOP: a link; ENOTDIR: a file
                    raise AccessError(f"{name} on the way is a link or not a folder; not followed") from None
                os.close(fd)
                fd = nxt
            return fd
        except BaseException:
            os.close(fd)
            raise

    def read_note(self, path: str) -> str | None:
        """The text of a writable file (for edits), or None if it doesn't exist. Links are refused."""
        parts = self.writable(path)
        try:
            d = self._open_dir(parts[:-1], create=False)
        except FileNotFoundError:
            return None
        try:
            fd = os.open(parts[-1], os.O_RDONLY | os.O_NOFOLLOW, dir_fd=d)
        except FileNotFoundError:
            return None
        except OSError:
            raise AccessError(f"{path} is a link; not followed") from None
        finally:
            os.close(d)
        with os.fdopen(fd, "r", encoding="utf-8", errors="replace") as f:
            return f.read()

    def write_note(self, path: str, text: str) -> str:
        """Write `text` to a writable path atomically; returns its absolute path."""
        parts = self.writable(path)
        d = self._open_dir(parts[:-1], create=True)
        try:
            tmp = f".{parts[-1]}.{secrets.token_hex(6)}.tmp"
            fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o644, dir_fd=d)
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as f:
                    f.write(text)
                # rename replaces a link at the target itself; it never writes through one
                os.rename(tmp, parts[-1], src_dir_fd=d, dst_dir_fd=d)
            except BaseException:
                try:
                    os.unlink(tmp, dir_fd=d)
                except FileNotFoundError:
                    pass
                raise
        finally:
            os.close(d)
        return os.path.join(self.notes, *parts)
