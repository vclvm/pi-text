import os
import sys

import pytest

from mlhs import sandbox
from mlhs.config import ConfigError, load


def test_profile(tmp_path):
    notes, home, user, project = tmp_path / 'my "notes"', tmp_path / ".mlhs", tmp_path / "me", tmp_path / "me" / "Projects" / "api"
    for p in (notes, home, user, project):
        p.mkdir(parents=True)
    text = sandbox.profile(str(notes), str(home), str(home / "config.yaml"), str(project), str(user),
                           str(tmp_path / "t"), extra_reads=[str(tmp_path / "jdk")])
    assert text.count("(") == text.count(")")                       # balanced
    reads = text.split("(deny file-read*)")[1].split("(deny file-write*)")[0]
    assert "(allow file-read-metadata)" in reads
    for p in (project, notes, home, tmp_path / "jdk"):
        assert f'(subpath "{str(p).replace(chr(34), chr(92) + chr(34))}")' in reads, p
    assert f'(subpath "{user}")' not in reads                         # not the home folder
    code = os.path.realpath(os.path.join(os.path.dirname(sandbox.__file__), ".."))
    assert f'(subpath "{code}")' in reads                              # mlhs's own code
    assert f'(subpath "{os.path.realpath(sys.base_prefix)}")' in reads  # the interpreter
    writes = text.split("(deny file-write*)")[1]
    assert f'(subpath "{tmp_path}/my \\"notes\\"")' in writes        # quoted
    assert f'(subpath "{home}/logs")' in writes and f'(literal "{home}/history")' in writes
    assert f'(subpath "{home}")' not in writes                         # not the venv, not the config
    deny_exec = text.split("(deny process-exec")[1]
    assert "/private/tmp" in deny_exec and str(home) not in deny_exec  # the venv's python must run
    assert text.index("(deny file-read*)") < text.index("(allow file-read*")   # later rules win in Seatbelt


def test_modes(tmp_path, monkeypatch):
    monkeypatch.setattr(sandbox, "available", lambda: False)
    assert sandbox.wanted("auto", tmp_path) == (False, "")
    assert sandbox.wanted("on", tmp_path)[0] is False and "only on macOS" in sandbox.wanted("on", tmp_path)[1]
    monkeypatch.setattr(sandbox, "available", lambda: True)
    use, note = sandbox.wanted("auto", tmp_path)
    assert not use and "mlhs sandbox test" in note
    sandbox.marker(tmp_path).write_text(sandbox.VERSION + "\n")
    assert sandbox.wanted("auto", tmp_path) == (True, "")
    sandbox.marker(tmp_path).write_text("0\n")                       # an older profile: test again
    assert sandbox.wanted("auto", tmp_path)[0] is False
    assert sandbox.wanted("off", tmp_path) == (False, "")
    assert sandbox.wanted("on", tmp_path) == (True, "")


def test_enter_runs_mlhs_again_under_the_profile(tmp_path, monkeypatch):
    seen = {}
    monkeypatch.setattr(os, "execve", lambda path, argv, env: seen.update(path=path, argv=argv, env=env))
    sandbox.enter(str(tmp_path), tmp_path / "home", tmp_path / "home" / "config.yaml", ["-c"], str(tmp_path))
    assert seen["path"] == "/usr/bin/sandbox-exec"
    assert seen["argv"][:3] == ["/usr/bin/sandbox-exec", "-f", str(tmp_path / "home" / "sandbox.sb")]
    assert seen["argv"][-3:] == ["-m", "mlhs", "-c"]
    assert seen["env"]["MLHS_SANDBOXED"] == "1" and seen["env"]["PYTHONDONTWRITEBYTECODE"] == "1"
    assert (tmp_path / "home" / "sandbox.sb").read_text().startswith(";; mlhs")


def test_config_values(tmp_path):
    f = tmp_path / "c.yaml"
    for written, read in (("off", "off"), ("on", "on"), ("auto", "auto"), ('"off"', "off")):
        f.write_text(f"sandbox: {written}\n")
        assert load(f, env={}).sandbox == read
    f.write_text("sandbox: maybe\n")
    with pytest.raises(ConfigError, match="sandbox"):
        load(f, env={})


def test_test_says_where_it_works(tmp_path, monkeypatch):
    monkeypatch.setattr(sandbox, "available", lambda: False)
    ok, rows = sandbox.test(str(tmp_path), tmp_path, tmp_path / "c.yaml", str(tmp_path))
    assert not ok and "only on macOS" in rows[0]


def test_the_company_ca_is_readable_under_seatbelt(tmp_path):
    ca = tmp_path / "certs" / "corp.crt"
    assert sandbox.reads_for(["/opt/jdk"], str(ca)) == ["/opt/jdk", str(ca)]
    assert sandbox.reads_for([], "off") == [] and sandbox.reads_for([], "") == []
    text = sandbox.profile(str(tmp_path / "n"), str(tmp_path / "h"), str(tmp_path / "h" / "c.yaml"),
                           extra_reads=sandbox.reads_for([], str(ca)))
    reads = text.split("(deny file-read*)")[1].split("(deny file-write*)")[0]
    assert f'(subpath "{os.path.realpath(ca)}")' in reads


def test_an_unreadable_ca_is_said_not_thrown(tmp_path):
    from mlhs.config import ConfigError
    from mlhs.network import ssl_context
    ca = tmp_path / "corp.crt"
    ca.write_text("-----BEGIN CERTIFICATE-----\nx\n-----END CERTIFICATE-----\n")
    ca.chmod(0)
    if os.access(ca, os.R_OK):                       # root reads anything
        pytest.skip("running as root")
    with pytest.raises(ConfigError, match="can't read"):
        ssl_context(str(ca))
