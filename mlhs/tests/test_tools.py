import os

import pytest

from mlhs.access import Areas
from mlhs.tools import Context, Registry, fs, notes


@pytest.fixture
def ctx(tmp_path):
    project = tmp_path / "p"
    (project / "src" / "main").mkdir(parents=True)
    (project / "src" / "main" / "App.java").write_text("class App {\n  void run() {}\n}\n")
    (project / "src" / "main" / "big.txt").write_text("".join(f"line {i}\n" for i in range(1, 3001)))
    (project / "node_modules" / "x").mkdir(parents=True)
    (project / "node_modules" / "x" / "App.java").write_text("class App {}\n")
    (project / "bin.dat").write_bytes(b"\0\1\2")
    (tmp_path / "secret.txt").write_text("class Secret {}\n")
    os.symlink(tmp_path, project / "up")
    return Context(Areas.create(project, tmp_path / "notes"))


@pytest.fixture
def tools():
    return Registry(fs.tools() + notes.tools())


def test_read_numbers_lines_and_pages(ctx, tools):
    out = tools.call("read", {"path": "src/main/App.java"}, ctx)
    assert out.startswith("src/main/App.java: lines 1-3 of 3")
    assert "     2\t  void run() {}" in out
    page = tools.call("read", {"path": "src/main/big.txt", "offset": 10, "limit": 5}, ctx)
    assert "lines 10-14 of 3000 (more: offset=15)" in page and "line 14" in page and "line 15" not in page


def test_read_refuses_what_it_should(ctx, tools):
    assert tools.call("read", {"path": "bin.dat"}, ctx).startswith("Error: bin.dat is a binary")
    assert tools.call("read", {"path": "src"}, ctx).startswith("Error: src is a folder")
    assert tools.call("read", {"path": "up/secret.txt"}, ctx).startswith("Error:")
    assert tools.call("read", {"path": "../secret.txt"}, ctx).startswith("Error:")
    assert tools.call("read", {}, ctx).startswith("Error:")
    assert tools.call("nope", {}, ctx).startswith("Error: there is no tool")


def test_ls_marks_folders_and_links(ctx, tools):
    out = tools.call("ls", {}, ctx)
    assert "src/" in out and "up@" in out and "bin.dat" in out


@pytest.mark.parametrize("rg", [True, False])
def test_find_and_grep_stay_inside_and_skip_links(ctx, tools, monkeypatch, rg):
    if not rg:
        monkeypatch.setattr(fs, "_rg", lambda: None)
    elif not fs._rg():
        pytest.skip("ripgrep is not installed")
    found = tools.call("find", {"pattern": "*.java"}, ctx)
    assert "src/main/App.java" in found and "secret" not in found.lower()
    hits = tools.call("grep", {"pattern": r"class \w+"}, ctx)
    assert "src/main/App.java:1:class App {" in hits
    assert "Secret" not in hits                      # not through the link up/
    assert tools.call("grep", {"pattern": "nothing-like-this"}, ctx).startswith("No matches")
    assert tools.call("grep", {"pattern": "("}, ctx).startswith("Error: bad regular expression")


def test_grep_python_fallback_skips_heavy_folders(ctx, tools, monkeypatch):
    monkeypatch.setattr(fs, "_rg", lambda: None)
    assert "node_modules" not in tools.call("grep", {"pattern": "class App"}, ctx)


def test_write_and_edit_notes(ctx, tools):
    out = tools.call("write", {"path": "tasks/initial/r.md", "content": "# R\n\n## A\n\ntodo\n"}, ctx)
    assert out.startswith("Created ")
    assert tools.call("edit", {"path": "tasks/initial/r.md", "old_text": "todo", "new_text": "done"}, ctx).startswith("Edited")
    assert open(os.path.join(ctx.areas.notes, "tasks/initial/r.md")).read().endswith("done\n")
    assert "not in the file" in tools.call("edit", {"path": "tasks/initial/r.md", "old_text": "zzz", "new_text": ""}, ctx)
    assert tools.call("write", {"path": "src/x.java", "content": "x"}, ctx).startswith("Error:")
    assert tools.call("write", {"path": os.path.join(ctx.areas.project, "x"), "content": "x"}, ctx).startswith("Error:")
    assert tools.call("write", {"path": "current-task.md", "content": "x"}, ctx).startswith("Error:")
    # the agent reads its notes by absolute path
    assert "## A" in tools.call("read", {"path": os.path.join(ctx.areas.notes, "tasks/initial/r.md")}, ctx)


def test_a_missing_path_says_where_things_are(ctx, tools):
    out = tools.call("grep", {"pattern": "x", "path": "investigations"}, ctx)
    assert out.startswith("Error: investigations doesn't exist.") and "its top level: bin.dat, node_modules/, src/, up/" in out
    assert f"The notes are at {ctx.areas.notes}" in out
    assert "doesn't exist" in tools.call("ls", {"path": "nope"}, ctx)


def test_notes_files_by_their_relative_name(ctx, tools):
    tools.call("write", {"path": "docs/index.md", "content": "# Docs"}, ctx)
    assert "# Docs" in tools.call("read", {"path": "docs/index.md"}, ctx)          # not in the project: the notes'
    assert "index.md" in tools.call("ls", {"path": "docs"}, ctx)
