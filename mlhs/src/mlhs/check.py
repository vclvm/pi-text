"""The report's check, without the model: before a run with an open case ends, the reports it wrote
are read and what they cite is verified.

  path:line, path:a-b           the file exists in the project (or the notes) and has those lines;
  path:line @ rev               the same in that revision (git), for code of another branch
  a bare file name (Retry.java:88) counts if some file of that name in the project has the line
  ABC-123                       a Jira key the case's tools read, or that the task or the case names
Problems go back to the model as a message, and it fixes the report (a few rounds at most).

Then the critic (critic_request): one request with a fresh context, holding only the question, what
"done" means, the evidence and the report. It answers whether the report answers that question.
"""

from __future__ import annotations

import os
import re
import subprocess

from .tools.fs import SKIP_DIRS
from .tools.git import GitError, rev, run

CITE = re.compile(r"(?<![\w/.-])((?:[\w@.-]+/)*[\w@.-]+\.[A-Za-z][A-Za-z0-9]{0,9}):(\d+)(?:\s*[-–]\s*(\d+))?"
                  r"(?:\s*@\s*([A-Za-z0-9._/~^-]+))?")
KEY = re.compile(r"(?<![A-Za-z0-9])([A-Z][A-Z0-9_]+-\d+)(?![0-9])")
NOT_FILES = {"http", "https"}
MAX_PROBLEMS = 15


def _lines(path: str) -> int | None:
    try:
        with open(path, "rb") as f:
            return sum(1 for _ in f)
    except OSError:
        return None


class Files:
    """Finding cited files: by path from the project root or the notes, else by name anywhere."""

    def __init__(self, project: str, notes: str):
        self.project, self.notes = project, notes
        self._by_name: dict[str, list[str]] | None = None

    def by_name(self, name: str) -> list[str]:
        if self._by_name is None:
            self._by_name = {}
            for root in (self.project, self.notes):          # the notes: files of inbox/, sources/, tasks/
                for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
                    dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS and not d.startswith(".")]
                    for f in filenames:
                        self._by_name.setdefault(f, []).append(os.path.join(dirpath, f))
        return self._by_name.get(name, [])

    def candidates(self, cited: str) -> list[str]:
        for root in (self.project, self.notes):
            p = os.path.normpath(os.path.join(root, cited))
            if p.startswith(root) and os.path.isfile(p):
                return [p]
        found = self.by_name(os.path.basename(cited))
        tail = "/" + cited.lstrip("./")
        return [p for p in found if "/" not in cited or p.endswith(tail)]


def _repo_lines(project: str, path: str, revision: str) -> int | None:
    top = project
    try:
        r = rev(revision)
        text = run(top, ["cat-file", "blob", "--end-of-options", f"{r}:{path}"], ok=(0,), timeout=20)
    except (GitError, subprocess.TimeoutExpired, OSError):
        return None
    return text.count("\n") + (0 if text.endswith("\n") or not text else 1)


def citation_problems(text: str, files: Files) -> list[str]:
    problems: list[str] = []
    seen = set()
    for m in CITE.finditer(text):
        path, start, end, revision = m.group(1), int(m.group(2)), int(m.group(3) or m.group(2)), m.group(4)
        if path.split(".")[0].lower() in NOT_FILES or (path, start, end, revision) in seen:
            continue
        seen.add((path, start, end, revision))
        shown = m.group(0).strip()
        if revision:
            n = _repo_lines(files.project, path, revision)
            if n is None:
                problems.append(f"`{shown}`: {path} isn't in revision {revision} (or that isn't a revision)")
            elif end > n:
                problems.append(f"`{shown}`: {path} has {n} lines in {revision}")
            continue
        found = files.candidates(path)
        if not found:
            problems.append(f"`{shown}`: there is no file {path} in the project or the notes "
                            "(code of another branch: write `path:line @ branch`)")
            continue
        counts = [n for n in (_lines(p) for p in found) if n is not None]
        if counts and all(end > n for n in counts):
            problems.append(f"`{shown}`: {path} has only {max(counts)} lines")
        if start > end:
            problems.append(f"`{shown}`: the range runs backwards")
    return problems


def key_problems(text: str, read: set[str], allowed_text: str) -> list[str]:
    known = read | set(KEY.findall(allowed_text))
    unknown = sorted({k for k in KEY.findall(text) if k not in known})
    if not unknown:
        return []
    return [f"{k} is named but was never read in this case (jira_issue/jira_related), nor named by the task: "
            "read it, or don't rely on it" for k in unknown]


def problems(reports: dict[str, str], files: Files, read_keys: set[str], allowed_text: str,
             jira: bool) -> list[str]:
    out = []
    for path, text in reports.items():
        name = os.path.basename(path)
        found = citation_problems(text, files)
        if jira:
            found += key_problems(text, read_keys, allowed_text)
        out += [f"{name}: {p}" for p in found]
    return out[:MAX_PROBLEMS] + ([f"… and {len(out) - MAX_PROBLEMS} more"] if len(out) > MAX_PROBLEMS else [])


def fix_message(found: list[str]) -> str:
    return ("[mlhs check] The report cites what can't be verified:\n" + "\n".join(f"- {p}" for p in found) +
            "\nCorrect each: the right path and lines (read the file to be sure), `path:line @ branch` for another "
            "revision, or remove the claim if it has no source. Then finish.")


# ---------------------------------------------------------------------------- the critic

CRITIC = """You check one thing: does the report answer the question it was written for? You see only the question, what "done" means, the evidence the investigation recorded and the report.

Answer in this form and nothing else:
VERDICT: answers | partly | misses
MISSING: what the question or "done" asks for that the report doesn't give (one line each), or "nothing"
UNSUPPORTED: claims of the report that no evidence backs (one line each), or "nothing"

"answers" only if the report addresses the question asked (not a neighbouring one) and meets "done"."""

MAX_REPORT_CHARS = 40_000


def critic_request(question: str, done_when: str, evidence: list[dict], reports: dict[str, str]) -> list[dict]:
    ev = "\n".join(f"- {e['id']}: {e['claim']} (source: {e['source']})" for e in evidence) or "(none)"
    body = "\n\n".join(f"### {os.path.basename(p)}\n{t[:MAX_REPORT_CHARS]}" for p, t in reports.items())
    return [{"role": "system", "content": CRITIC},
            {"role": "user", "content": f"QUESTION: {question}\nDONE WHEN: {done_when}\n\nEVIDENCE:\n{ev}\n\nREPORT:\n{body}"}]


def verdict(reply: str) -> tuple[str, str]:
    """("answers"|"partly"|"misses"|"", the rest of the reply)."""
    m = re.search(r"VERDICT:\s*(answers|partly|misses)", reply, re.I)
    return (m.group(1).lower() if m else ""), reply[m.end():].strip() if m else reply.strip()
