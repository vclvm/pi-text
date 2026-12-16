"""The security boundary: every way out of the project and the notes' writable folders is refused."""

import os

import pytest

from mlhs.access import AccessError, Areas


@pytest.fixture
def areas(tmp_path):
    project = tmp_path / "Projects" / "api"
    (project / "src").mkdir(parents=True)
    (project / "src" / "App.java").write_text("class App {}\n")
    notes = tmp_path / "ws" / "api"
    (notes / ".context").mkdir(parents=True)
    (notes / ".context" / "AGENTS.md").write_text("rules\n")
    (notes / "current-task.md").write_text("task\n")
    (tmp_path / "secret").write_text("top secret\n")
    (tmp_path / "outside").mkdir()
    return Areas.create(project, notes)


def test_reads_inside_both_areas(areas):
    assert areas.resolve("src/App.java").endswith("src/App.java")
    assert areas.resolve(os.path.join(areas.notes, "current-task.md")).endswith("current-task.md")
    assert areas.resolve(".") == areas.project


@pytest.mark.parametrize("path", ["../../secret", "/etc/passwd", "src/../../../secret", "~/.ssh/id_rsa",
                                  "~", "", "   ", "src/\0x"])
def test_reading_outside_is_refused(areas, path):
    with pytest.raises(AccessError):
        areas.resolve(path)


def test_link_out_of_the_project_is_refused(areas, tmp_path):
    os.symlink(tmp_path / "secret", os.path.join(areas.project, "leak"))
    os.symlink(tmp_path / "outside", os.path.join(areas.project, "leakdir"))
    with pytest.raises(AccessError, match="link"):
        areas.resolve("leak")
    with pytest.raises(AccessError):
        areas.resolve("leakdir/anything")


def test_link_inside_the_project_is_fine(areas):
    os.symlink("src/App.java", os.path.join(areas.project, "alias"))
    assert areas.resolve("alias").endswith("src/App.java")


def test_notes_inside_the_project_are_refused(tmp_path):
    (tmp_path / "p").mkdir()
    with pytest.raises(ValueError):
        Areas.create(tmp_path / "p", tmp_path / "p" / "notes")
    with pytest.raises(ValueError):
        Areas.create(tmp_path / "p", tmp_path)


# ---------------------------------------------------------------------------- writing

def test_writes_into_the_writable_folders(areas):
    p = areas.write_note("tasks/initial/report.md", "# Report\n")
    assert open(p).read() == "# Report\n"
    assert areas.write_note(os.path.join(areas.notes, "docs", "index.md"), "x").startswith(areas.notes)
    areas.write_note(".context/scratch/plan.md", "- [ ] a")
    assert areas.read_note(".context/scratch/plan.md") == "- [ ] a"


@pytest.mark.parametrize("path", [
    ".context/AGENTS.md", "current-task.md", "inbox/app.log", ".context/memory.md", ".context/state/state.json",
    "tasks", "tasks/../.context/AGENTS.md", "../api2/tasks/x.md", "/etc/x", "src/App.java",
    "docs/../../../../outside/x", ".context/scratch/../AGENTS.md", "~/x",
])
def test_writing_elsewhere_is_refused(areas, path):
    with pytest.raises(AccessError):
        areas.write_note(path, "pwned")


def test_writing_into_the_project_by_absolute_path_is_refused(areas):
    with pytest.raises(AccessError):
        areas.write_note(os.path.join(areas.project, "src", "App.java"), "pwned")
    assert open(os.path.join(areas.project, "src", "App.java")).read() == "class App {}\n"


def test_link_planted_as_a_folder_is_not_followed(areas, tmp_path):
    os.makedirs(os.path.join(areas.notes, "tasks"), exist_ok=True)
    os.symlink(tmp_path / "outside", os.path.join(areas.notes, "tasks", "evil"))
    with pytest.raises(AccessError, match="link"):
        areas.write_note("tasks/evil/x.md", "pwned")
    assert not (tmp_path / "outside" / "x.md").exists()


def test_link_planted_as_the_writable_root_is_not_followed(areas, tmp_path):
    os.symlink(tmp_path / "outside", os.path.join(areas.notes, "docs"))
    with pytest.raises(AccessError):
        areas.write_note("docs/index.md", "pwned")
    assert not (tmp_path / "outside" / "index.md").exists()


def test_link_planted_as_the_file_is_replaced_not_written_through(areas, tmp_path):
    os.makedirs(os.path.join(areas.notes, "docs"))
    target = os.path.join(areas.notes, "docs", "index.md")
    os.symlink(tmp_path / "secret", target)
    with pytest.raises(AccessError):
        areas.read_note("docs/index.md")       # an edit can't read through it
    areas.write_note("docs/index.md", "new")   # a write replaces the link itself
    assert not os.path.islink(target) and open(target).read() == "new"
    assert (tmp_path / "secret").read_text() == "top secret\n"


def test_link_to_the_project_inside_the_notes_is_refused_for_writing(areas):
    os.makedirs(os.path.join(areas.notes, "tasks"))
    os.symlink(areas.project, os.path.join(areas.notes, "tasks", "repo"))
    with pytest.raises(AccessError):
        areas.write_note("tasks/repo/src/App.java", "pwned")
    assert open(os.path.join(areas.project, "src", "App.java")).read() == "class App {}\n"


def test_no_temporary_files_left_behind(areas):
    areas.write_note("docs/a.md", "1")
    areas.write_note("docs/a.md", "2")
    assert sorted(os.listdir(os.path.join(areas.notes, "docs"))) == ["a.md"]


def test_denied_folders_stay_unreadable_inside_the_project(tmp_path):
    project = tmp_path / "home"
    (project / ".mlhs").mkdir(parents=True)
    (project / ".mlhs" / "config.yaml").write_text("key: sk\n")
    (project / "code.py").write_text("x\n")
    areas = Areas.create(project, tmp_path / "notes", deny=(str(project / ".mlhs"),))
    assert areas.resolve("code.py")
    with pytest.raises(AccessError, match="tokens"):
        areas.resolve(".mlhs/config.yaml")
    os.symlink(project / ".mlhs" / "config.yaml", project / "alias")
    with pytest.raises(AccessError):
        areas.resolve("alias")


def test_a_denied_file_leaves_its_folder_readable(tmp_path):
    project = tmp_path / "Projects" / "api"
    project.mkdir(parents=True)
    (tmp_path / "Projects" / "mlhs.yaml").write_text("key: sk\n")
    areas = Areas.create(tmp_path / "Projects", tmp_path / "notes", deny=(str(tmp_path / "Projects" / "mlhs.yaml"),))
    assert areas.resolve("api") and areas.resolve(".")
    with pytest.raises(AccessError):
        areas.resolve("mlhs.yaml")
