"""Which project mlhs runs in, and its notes folder:
the repository's root when mlhs starts inside a repository under the projects folder (so a module
of it shares the notes), otherwise the folder itself; <notes>/<its path below the projects folder>.
"""

from __future__ import annotations

import os
import subprocess


class ProjectError(Exception):
    pass


def _inside(path: str, root: str) -> bool:
    return path == root or path.startswith(root.rstrip(os.sep) + os.sep)


def git_toplevel(path: str) -> str | None:
    try:
        p = subprocess.run(["git", "-C", path, "-c", "core.fsmonitor=", "rev-parse", "--show-toplevel"],
                           capture_output=True, text=True, timeout=10,
                           env={**os.environ, "GIT_TERMINAL_PROMPT": "0", "GIT_OPTIONAL_LOCKS": "0",
                                "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull})
    except (OSError, subprocess.TimeoutExpired):
        return None
    top = p.stdout.strip()
    return os.path.realpath(top) if p.returncode == 0 and top else None


def project_root(cwd: str, projects: str) -> str:
    cwd, projects = os.path.realpath(cwd), os.path.realpath(projects)
    top = git_toplevel(cwd)
    if top and _inside(top, projects):
        return top
    return cwd


def notes_for(root: str, notes_root: str, projects: str) -> str:
    root, projects = os.path.realpath(root), os.path.realpath(projects)
    notes_root = os.path.realpath(os.path.expanduser(notes_root))
    if root == projects:
        return os.path.join(notes_root, os.path.basename(projects))
    if _inside(root, projects):
        return os.path.join(notes_root, os.path.relpath(root, projects))
    raise ProjectError(f"{root} is not under the projects folder {projects}: start mlhs in a project "
                       "there, set workspace.projects in the config, or pass --notes")
