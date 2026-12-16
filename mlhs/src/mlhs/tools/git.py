"""Reading git: repositories, branches, history, diffs, files and folders of any revision, search in a
revision, blame. Nothing that changes a repository, its refs or its index, and nothing that talks
to a remote.

git runs without a shell, from a fixed list of subcommands, with everything a repository's own
config or .gitattributes could make it run turned off: hooks, fsmonitor, external diff drivers,
textconv, pagers, signature checks (gpg), every transport protocol. Revisions from the model are
checked (no leading "-", no shell or option tricks) and go after --end-of-options; paths go after
"--", relative to the repository, and must stay inside it.

Paths are given relative to the project (like the other tools); `repo` picks a repository when the
project holds several (an umbrella folder of services).
"""

from __future__ import annotations

import os
import re
import subprocess

from . import Context, Tool, schema

SAFE = ["-c", "core.fsmonitor=false", "-c", "core.hooksPath=/dev/null", "-c", "protocol.allow=never",
        "-c", "core.pager=cat", "-c", "color.ui=never", "-c", "log.showSignature=false",
        "-c", "diff.external=", "-c", "core.untrackedCache=false", "--no-pager", "--no-optional-locks"]
ALLOWED = {"rev-parse", "for-each-ref", "log", "show", "diff", "grep", "ls-tree", "blame", "cat-file",
           "merge-base", "symbolic-ref", "status"}
REV = re.compile(r"^[A-Za-z0-9._/@{}~^:+-]{1,200}$")
MAX_CHARS = 60_000
MAX_REPOS = 50
TIMEOUT = 60
SKIP = {"node_modules", "target", "build", "dist", ".idea", ".gradle", "venv", ".venv", "out"}


class GitError(Exception):
    pass


def env() -> dict:
    keep = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    # Neither the system's nor the user's git config: nothing there may run, and Seatbelt lets mlhs
    # read none of the home folder anyway
    return {**keep, "GIT_TERMINAL_PROMPT": "0", "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull,
            "GIT_OPTIONAL_LOCKS": "0",
            "GIT_PAGER": "cat", "PAGER": "cat", "LC_ALL": "C.UTF-8"}


def run(repo: str, args: list[str], timeout: int = TIMEOUT, ok: tuple = (0,)) -> str:
    if args[0] not in ALLOWED:
        raise GitError(f"git {args[0]} is not allowed")
    p = subprocess.run(["git", "-C", repo, *SAFE, *args], capture_output=True, text=True, errors="replace",
                       timeout=timeout, env=env(), stdin=subprocess.DEVNULL)
    if p.returncode not in ok:
        raise GitError(p.stderr.strip()[:500] or f"git {args[0]} failed ({p.returncode})")
    return p.stdout


def rev(value, name: str = "revision") -> str:
    v = str(value or "").strip()
    if not v or v.startswith("-") or not REV.match(v) or ".." in v:
        raise GitError(f"{name} {value!r} is not a revision (a branch, tag, commit or HEAD~2)")
    return v


def range_(value) -> str:
    """A revision or a range (a..b, a...b)."""
    v = str(value or "").strip()
    parts = re.split(r"\.{2,3}", v)
    if not v or len(parts) > 2 or any(p and (p.startswith("-") or not REV.match(p)) for p in parts):
        raise GitError(f"{value!r} is not a revision or a range like main..feature")
    return v


def _cut(text: str, hint: str = "") -> str:
    return text if len(text) <= MAX_CHARS else text[:MAX_CHARS] + f"\n… cut at {MAX_CHARS} characters{hint}"


# ---------------------------------------------------------------------------- repositories

def repositories(root: str) -> list[str]:
    """The project's repositories: its root (if it is one) and those below, not inside each other's
    ignored folders; relative to the root."""
    found = []
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        if ".git" in dirnames or ".git" in filenames:
            found.append(os.path.relpath(dirpath, root))
        dirnames[:] = sorted(d for d in dirnames if d != ".git" and d not in SKIP and not d.startswith("."))
        if dirpath != root and os.path.relpath(dirpath, root).count(os.sep) >= 3:
            dirnames[:] = []
        if len(found) >= MAX_REPOS:
            break
    return found


def _inside(path: str, root: str) -> bool:
    return path == root or path.startswith(root.rstrip(os.sep) + os.sep)


def repo_dir(ctx: Context, repo: str | None) -> str:
    root = ctx.areas.project
    if repo:
        real = ctx.areas.resolve(repo)
        if not _inside(real, root):
            raise GitError(f"{repo} is not in the project")
        top = run(real, ["rev-parse", "--show-toplevel"]).strip()
        if not _inside(os.path.realpath(top), root):
            raise GitError(f"{repo} is not in a repository of the project")
        return os.path.realpath(top)
    if os.path.exists(os.path.join(root, ".git")):
        return root
    repos = [r for r in repositories(root) if r != "."]
    if len(repos) == 1:
        return os.path.join(root, repos[0])
    listed = ", ".join(repos[:20]) or "none"
    raise GitError(f"the project holds several repositories; say which with repo: {listed}")


def in_repo(ctx: Context, top: str, path: str | None) -> str | None:
    """A project-relative (or absolute) path as a path inside the repository, lexically: it may not
    exist in the worktree (another branch)."""
    if not path:
        return None
    if "\0" in path:
        raise GitError("a path must not contain NUL")
    full = os.path.normpath(path if os.path.isabs(path) else os.path.join(ctx.areas.project, path))
    if full != top and not full.startswith(top + os.sep) and not os.path.isabs(path):
        full = os.path.normpath(os.path.join(top, path))            # given relative to the repository
    if full != top and not full.startswith(top + os.sep):
        raise GitError(f"{path} is not inside the repository {os.path.relpath(top, ctx.areas.project)} "
                       "(a path relative to the project or to the repository)")
    rel = os.path.relpath(full, top)
    return "." if rel == "." else rel


def _shown(ctx: Context, top: str) -> str:
    rel = os.path.relpath(top, ctx.areas.project)
    return "the project" if rel == "." else rel


# ---------------------------------------------------------------------------- tools

def git_repos(args: dict, ctx: Context) -> str:
    rows = []
    for rel in repositories(ctx.areas.project):
        top = os.path.join(ctx.areas.project, rel)
        try:
            branch = run(top, ["rev-parse", "--abbrev-ref", "HEAD"]).strip()
            head = run(top, ["log", "-1", "--format=%h %cs %s", "--end-of-options", "HEAD"]).strip()
            default = run(top, ["symbolic-ref", "--short", "-q", "refs/remotes/origin/HEAD"], ok=(0, 1)).strip()
        except (GitError, subprocess.TimeoutExpired) as e:
            rows.append(f"- {rel}: {e}")
            continue
        rows.append(f"- {rel}: on {branch} ({head})" + (f"; default branch {default}" if default else ""))
    return "\n".join(rows) or "No git repository in the project"


def git_branches(args: dict, ctx: Context) -> str:
    top = repo_dir(ctx, args.get("repo"))
    refs = ["refs/heads"] + (["refs/remotes"] if args.get("remote", True) else [])
    pattern = str(args.get("pattern") or "").strip()
    limit = max(1, min(int(args.get("limit") or 100), 500))
    fmt = "%(refname:short)\t%(committerdate:short)\t%(authorname)\t%(subject)"
    out = run(top, ["for-each-ref", "--sort=-committerdate", f"--format={fmt}", *refs])
    from ..services.jira import keys_in
    projects = ctx.extra.get("jira_projects")
    rows = []
    for line in out.splitlines():
        name, date, author, subject = (line.split("\t") + ["", "", "", ""])[:4]
        if name.endswith("/HEAD") or (pattern and pattern.lower() not in name.lower()):
            continue
        keys = keys_in(name, projects() if callable(projects) else None, any_case=True)
        rows.append(f"{name}  {date}  {author}  {subject[:80]}" + (f"  [{', '.join(keys)}]" if keys else ""))
    more = len(rows) - limit
    head = f"Branches of {_shown(ctx, top)}, newest commit first (name, date, author, subject, [Jira keys]):"
    return "\n".join([head, *rows[:limit]]) + (f"\n… and {more} more (pattern narrows)" if more > 0 else "")


def git_log(args: dict, ctx: Context) -> str:
    top = repo_dir(ctx, args.get("repo"))
    limit = max(1, min(int(args.get("limit") or 30), 300))
    cmd = ["log", f"-n{limit}", "--format=%h %cs %an%x09%s", "--no-ext-diff", "--no-textconv"]
    if args.get("search"):
        cmd.append(f"-S{args['search']}")
    if args.get("grep"):
        cmd += [f"--grep={args['grep']}", "-i"]
    if args.get("merges") is False:
        cmd.append("--no-merges")
    if args.get("stat"):
        cmd.append("--stat")
    cmd += ["--end-of-options", range_(args.get("range") or "HEAD")]
    path = in_repo(ctx, top, args.get("path"))
    if path:
        cmd += ["--", path]
    out = run(top, cmd, timeout=120)
    return _cut(out.strip() or "No commits", "; narrow the range or the path")


def git_diff(args: dict, ctx: Context) -> str:
    top = repo_dir(ctx, args.get("repo"))
    base = rev(args.get("base"), "base")
    head = str(args.get("head") or "HEAD").strip()
    worktree = head.upper() == "WORKTREE"
    if not worktree:
        head = rev(head, "head")
    spec = base if worktree else (f"{base}...{head}" if args.get("merge_base", True) else f"{base}..{head}")
    path = in_repo(ctx, top, args.get("path"))
    tail = ["--", path] if path else []
    stat = run(top, ["diff", "--no-ext-diff", "--no-textconv", "--stat=200", "--end-of-options", spec, *tail])
    if args.get("stat_only"):
        return stat.strip() or "No differences"
    patch = run(top, ["diff", "--no-ext-diff", "--no-textconv", "-U5", "--end-of-options", spec, *tail], timeout=120)
    if not patch.strip():
        return "No differences"
    if len(patch) > MAX_CHARS:
        return (stat.strip() + f"\n\nThe whole diff is {len(patch)} characters, too much at once: "
                "ask again with path for one file or folder at a time.")
    return f"{stat.strip()}\n\n{patch}"


def git_show(args: dict, ctx: Context) -> str:
    top = repo_dir(ctx, args.get("repo"))
    r = rev(args.get("rev") or "HEAD")
    path = in_repo(ctx, top, args.get("path"))
    if not path:
        out = run(top, ["show", "--no-ext-diff", "--no-textconv", "--stat", "-p", "-U5",
                        "--format=commit %H%nAuthor: %an <%ae>%nDate:   %ci%n%n%B", "--end-of-options", r], timeout=120)
        return _cut(out, "; use path to see one file of the commit")
    obj = f"{r}:{'' if path == '.' else path}"
    kind = run(top, ["cat-file", "-t", "--end-of-options", obj], ok=(0, 128)).strip()
    if not kind:
        return f"Error: {path} doesn't exist in {r}"
    if kind == "tree":
        names = []
        for line in run(top, ["ls-tree", "--end-of-options", obj]).splitlines():
            meta, _, name = line.partition("\t")     # <mode> <type> <object>\t<name>
            names.append(name + ("/" if meta.split(" ")[1:2] == ["tree"] else ""))
        return f"{path} at {r}:\n" + ("\n".join(names) or "(empty)")
    if kind != "blob":
        return f"Error: {path} at {r} is a {kind}"
    text = run(top, ["cat-file", "blob", "--end-of-options", obj])
    if "\0" in text[:8192]:
        return f"Error: {path} at {r} is a binary file"
    lines = text.splitlines()
    offset = max(1, int(args.get("offset") or 1))
    limit = max(1, min(int(args.get("limit") or 2000), 2000))
    chunk = lines[offset - 1: offset - 1 + limit]
    last = offset - 1 + len(chunk)
    head = f"{path} at {r}: lines {offset}-{last} of {len(lines)}" + (f" (more: offset={last + 1})" if last < len(lines) else "")
    return _cut(head + "\n" + "\n".join(f"{offset + i:>6}\t{l[:2000]}" for i, l in enumerate(chunk)))


def git_grep(args: dict, ctx: Context) -> str:
    top = repo_dir(ctx, args.get("repo"))
    pattern = args.get("pattern")
    if not isinstance(pattern, str) or not pattern:
        return "Error: pattern is required"
    r = rev(args.get("rev") or "HEAD")
    cmd = ["grep", "-n", "-I", "--no-textconv", "-E", "--max-count=50"]
    if args.get("ignore_case"):
        cmd.append("-i")
    cmd += ["-e", pattern, "--end-of-options", r]
    path = in_repo(ctx, top, args.get("path"))
    if path:
        cmd += ["--", path]
    out = run(top, cmd, ok=(0, 1), timeout=120)
    if not out.strip():
        return f"No matches for {pattern!r} in {r}"
    lines = out.splitlines()
    shown = lines[:300]
    return _cut("\n".join(shown) + (f"\n… {len(lines) - 300} more lines" if len(lines) > 300 else ""))


def git_blame(args: dict, ctx: Context) -> str:
    top = repo_dir(ctx, args.get("repo"))
    path = in_repo(ctx, top, args.get("path"))
    if not path or path == ".":
        return "Error: path of a file is required"
    start = max(1, int(args.get("start") or 1))
    end = max(start, min(int(args.get("end") or start + 50), start + 400))
    cmd = ["blame", "--no-textconv", "-s", "--date=short", "-c", f"-L{start},{end}"]
    if args.get("rev"):
        cmd += ["--end-of-options", rev(args["rev"])]
    out = run(top, [*cmd, "--", path], timeout=120)
    # -c with -s: <hash>\t<line>)<text>; dates from a second pass would cost a lot, the log has them
    return _cut(out.strip() or "Nothing to blame") + "\n(git_show rev=<hash> shows a commit)"


def tools() -> list[Tool]:
    repo = {"type": "string", "description": "The repository, relative to the project, when it holds several"}
    path = {"type": "string", "description": "Relative to the project; need not exist in the worktree"}
    return [
        Tool("git_repos", "List the git repositories of the project: current branch, last commit, default branch.",
             schema({}), git_repos, lambda a: "git repositories"),
        Tool("git_branches", "List branches (local and remote), newest first, with the Jira keys in their names.",
             schema({"repo": repo, "pattern": {"type": "string", "description": "Only names containing this"},
                     "remote": {"type": "boolean", "description": "Include remote branches (default true)"},
                     "limit": {"type": "integer"}}),
             git_branches, lambda a: f"git branches {a.get('pattern') or ''}".strip()),
        Tool("git_log", "Commit history: of a revision or range (main..feature), a path, commits adding or removing "
             "a string (search) or mentioning words (grep).",
             schema({"repo": repo, "range": {"type": "string", "description": "A revision or a range; default HEAD"},
                     "path": path, "search": {"type": "string", "description": "Commits that add or remove this string (-S)"},
                     "grep": {"type": "string", "description": "Commits whose message matches"},
                     "merges": {"type": "boolean"}, "stat": {"type": "boolean", "description": "Files changed per commit"},
                     "limit": {"type": "integer"}}),
             git_log, lambda a: f"git log {a.get('range') or 'HEAD'} {a.get('path') or ''}".strip()),
        Tool("git_diff", "Differences between revisions: by default what head changed since it branched off base "
             "(base...head, like a merge request). head WORKTREE: uncommitted changes against base.",
             schema({"repo": repo, "base": {"type": "string", "description": "e.g. origin/main"},
                     "head": {"type": "string", "description": "Default HEAD; WORKTREE for uncommitted"},
                     "path": path, "stat_only": {"type": "boolean"},
                     "merge_base": {"type": "boolean", "description": "From the merge base (default true)"}}, ["base"]),
             git_diff, lambda a: f"git diff {a.get('base')}...{a.get('head') or 'HEAD'} {a.get('path') or ''}".strip()),
        Tool("git_show", "A commit (message, files, patch); or with path, a file or folder as it is in a revision, "
             "e.g. another branch, without checking it out.",
             schema({"repo": repo, "rev": {"type": "string", "description": "Commit, branch or tag; default HEAD"},
                     "path": path, "offset": {"type": "integer"}, "limit": {"type": "integer"}}),
             git_show, lambda a: f"git show {a.get('rev') or 'HEAD'}{':' + a['path'] if a.get('path') else ''}"),
        Tool("git_grep", "Search files of a revision (another branch, a tag) with a regular expression.",
             schema({"repo": repo, "pattern": {"type": "string"}, "rev": {"type": "string", "description": "Default HEAD"},
                     "path": path, "ignore_case": {"type": "boolean"}}, ["pattern"]),
             git_grep, lambda a: f"git grep {a.get('pattern')!r} in {a.get('rev') or 'HEAD'}"),
        Tool("git_blame", "Who changed which lines last, and in which commit.",
             schema({"repo": repo, "path": path, "start": {"type": "integer"}, "end": {"type": "integer"},
                     "rev": {"type": "string"}}, ["path"]),
             git_blame, lambda a: f"git blame {a.get('path')}:{a.get('start') or 1}"),
    ]
