"""The git tools against real repositories, including a hostile one."""

import os
import subprocess

import pytest

from mlhs.access import Areas
from mlhs.tools import Context, Registry, git


def sh(cwd, *args):
    subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True,
                   env={**os.environ, "GIT_AUTHOR_NAME": "Ann", "GIT_AUTHOR_EMAIL": "a@x", "GIT_COMMITTER_NAME": "Ann",
                        "GIT_COMMITTER_EMAIL": "a@x", "GIT_CONFIG_GLOBAL": "/dev/null"})


def make_repo(path):
    path.mkdir(parents=True)
    sh(path, "init", "-q", "-b", "main")
    (path / "src").mkdir()
    (path / "src" / "Retry.java").write_text("class Retry {\n  int attempts = 3;\n}\n")
    sh(path, "add", ".")
    sh(path, "commit", "-q", "-m", "ABC-1 initial retry")
    sh(path, "checkout", "-q", "-b", "feature/abc-123-longer-retry")
    (path / "src" / "Retry.java").write_text("class Retry {\n  int attempts = 5;\n  long backoff = 200;\n}\n")
    (path / "src" / "New.java").write_text("class New {}\n")
    sh(path, "add", ".")
    sh(path, "commit", "-q", "-m", "ABC-123 more attempts with backoff")
    sh(path, "checkout", "-q", "main")
    sh(path, "branch", "bugfix/XYZ-9-npe")
    return path


@pytest.fixture
def ctx(tmp_path):
    repo = make_repo(tmp_path / "Projects" / "api")
    return Context(Areas.create(repo, tmp_path / "notes"))


@pytest.fixture
def tools():
    return Registry(git.tools())


def test_branches_carry_jira_keys(ctx, tools):
    out = tools.call("git_branches", {}, ctx)
    assert "feature/abc-123-longer-retry" in out and "[ABC-123]" in out and "[XYZ-9]" in out
    assert "main" in out and "Branches of the project" in out


def test_log_diff_show_grep_blame(ctx, tools):
    log = tools.call("git_log", {"range": "main..feature/abc-123-longer-retry"}, ctx)
    assert "ABC-123 more attempts" in log and "initial" not in log
    assert "more attempts" in tools.call("git_log", {"range": "feature/abc-123-longer-retry", "search": "backoff"}, ctx)
    diff = tools.call("git_diff", {"base": "main", "head": "feature/abc-123-longer-retry"}, ctx)
    assert "+  long backoff = 200;" in diff and "src/New.java" in diff
    assert "New.java" in tools.call("git_diff", {"base": "main", "head": "feature/abc-123-longer-retry", "stat_only": True}, ctx)
    other = tools.call("git_show", {"rev": "feature/abc-123-longer-retry", "path": "src/Retry.java"}, ctx)
    assert "src/Retry.java at feature/abc-123-longer-retry: lines 1-4 of 4" in other and "attempts = 5" in other
    assert open(os.path.join(ctx.areas.project, "src/Retry.java")).read().count("attempts = 3")   # not checked out
    tree = tools.call("git_show", {"rev": "feature/abc-123-longer-retry", "path": "src"}, ctx)
    assert "New.java" in tree and "Retry.java" in tree
    assert "Author: Ann" in tools.call("git_show", {"rev": "feature/abc-123-longer-retry"}, ctx)
    assert "backoff" in tools.call("git_grep", {"pattern": "backoff", "rev": "feature/abc-123-longer-retry"}, ctx)
    assert tools.call("git_grep", {"pattern": "backoff"}, ctx).startswith("No matches")
    assert "attempts = 3" in tools.call("git_blame", {"path": "src/Retry.java", "start": 1, "end": 3}, ctx)
    assert "on main" in tools.call("git_repos", {}, ctx)
    assert "doesn't exist" in tools.call("git_show", {"rev": "main", "path": "src/New.java"}, ctx)


@pytest.mark.parametrize("args", [
    {"rev": "--output=/tmp/pwned"}, {"rev": "-p"}, {"rev": "main;rm -rf /"}, {"rev": "$(id)"},
    {"rev": "main", "path": "../../etc/passwd"}, {"rev": "main", "path": "/etc/passwd"},
])
def test_option_and_path_injection_is_refused(ctx, tools, args):
    assert tools.call("git_show", args, ctx).startswith("Error:")
    assert not os.path.exists("/tmp/pwned")


def test_range_and_diff_injection_is_refused(ctx, tools):
    assert tools.call("git_log", {"range": "--output=/tmp/pwned2"}, ctx).startswith("Error:")
    assert tools.call("git_diff", {"base": "--ext-diff", "head": "HEAD"}, ctx).startswith("Error:")
    assert tools.call("git_diff", {"base": "main", "head": "-R"}, ctx).startswith("Error:")
    assert tools.call("git_log", {"range": "a..b..c"}, ctx).startswith("Error:")
    assert not os.path.exists("/tmp/pwned2")


def test_a_hostile_repository_runs_nothing(tmp_path, tools):
    repo = make_repo(tmp_path / "Projects" / "evil")
    marker = tmp_path / "ran"
    script = tmp_path / "evil.sh"
    script.write_text(f"#!/bin/sh\ntouch {marker}\ncat\n")
    script.chmod(0o755)
    for key in ("core.fsmonitor", "diff.external", "core.pager", "diff.java.textconv", "gpg.program",
                "core.hooksPath"):
        sh(repo, "config", key, str(script) if key != "core.hooksPath" else str(tmp_path))
    (tmp_path / "post-checkout").write_text(f"#!/bin/sh\ntouch {marker}\n")
    sh(repo, "config", "log.showSignature", "true")
    (repo / ".gitattributes").write_text("*.java diff=java\n")
    ctx = Context(Areas.create(repo, tmp_path / "notes"))
    for name, args in [("git_diff", {"base": "main", "head": "feature/abc-123-longer-retry"}),
                       ("git_log", {"range": "feature/abc-123-longer-retry", "stat": True}),
                       ("git_show", {"rev": "feature/abc-123-longer-retry"}),
                       ("git_show", {"rev": "feature/abc-123-longer-retry", "path": "src/Retry.java"}),
                       ("git_grep", {"pattern": "attempts", "rev": "feature/abc-123-longer-retry"}),
                       ("git_blame", {"path": "src/Retry.java"}), ("git_branches", {}), ("git_repos", {})]:
        out = tools.call(name, args, ctx)
        assert not out.startswith("Error:"), (name, out)
    assert not marker.exists()


def test_umbrella_folder_with_several_repositories(tmp_path, tools):
    root = tmp_path / "Projects" / "all"
    make_repo(root / "be" / "orders")
    make_repo(root / "be" / "billing")
    ctx = Context(Areas.create(root, tmp_path / "notes"))
    listed = tools.call("git_repos", {}, ctx)
    assert "be/orders: on main" in listed and "be/billing: on main" in listed
    assert "several repositories" in tools.call("git_branches", {}, ctx)
    out = tools.call("git_show", {"repo": "be/orders", "rev": "feature/abc-123-longer-retry",
                                  "path": "be/orders/src/Retry.java"}, ctx)
    assert "attempts = 5" in out
    assert tools.call("git_show", {"repo": "be/orders", "rev": "main", "path": "be/billing/src/Retry.java"}, ctx).startswith("Error:")
    assert tools.call("git_log", {"repo": "../.."}, ctx).startswith("Error:")


def test_paths_relative_to_the_repository_work_too(tmp_path, tools):
    root = tmp_path / "Projects" / "all"
    make_repo(root / "be" / "orders")
    ctx = Context(Areas.create(root, tmp_path / "notes"))
    by_project = tools.call("git_log", {"repo": "be/orders", "path": "be/orders/src/Retry.java"}, ctx)
    by_repo = tools.call("git_log", {"repo": "be/orders", "path": "src/Retry.java"}, ctx)
    assert by_project == by_repo and "initial retry" in by_repo
