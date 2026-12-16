"""The second layer on macOS: mlhs runs under Seatbelt (sandbox-exec), so that even a bug in its own
checks (access.py) can't write outside the project's notes, read your keys or run a program it wrote.

The profile (made for each start, with the real paths of this project):
  - reading: only the project, its notes, ~/.mlhs, mlhs's own code, the Python mlhs runs on, git
    and rg, and the system's folders (SYSTEM_READ). Nothing else of the home folder: not ~/.ssh, not
    other projects, not Documents. Names and sizes (stat) stay visible everywhere, contents don't;
  - writing: only the project's notes folder, ~/.mlhs/logs, ~/.mlhs/history, ~/.mlhs/web-hosts.txt
    (not its config, its venv or its commands), the temporary folders and the terminal;
  - running a program from the folders it may write to: never.
The network stays as it is: the web tools need the public web, and their rules are mlhs's (web.py).

sandbox: auto (the default) uses it on macOS once `mlhs sandbox test` has passed on this machine;
on requires it; off never. sandbox-exec is deprecated by Apple but works on current macOS; the test
is how you know it does on yours.
"""

from __future__ import annotations

import os
import platform
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

VERSION = "4"                       # bump when the profile changes: `mlhs sandbox test` must pass again
SANDBOX_EXEC = "/usr/bin/sandbox-exec"


def available() -> bool:
    return platform.system() == "Darwin" and os.path.exists(SANDBOX_EXEC)


def _q(path: str) -> str:
    return '"' + path.replace("\\", "\\\\").replace('"', '\\"') + '"'


def _real(path: str | Path) -> str:
    return os.path.realpath(os.path.expanduser(str(path)))


# Read by every macOS program, or by the ones mlhs runs (git, rg, pbcopy): the system, developer
# tools, Homebrew, the temporary folders, the terminal. Not the home folder.
SYSTEM_READ = ("/System", "/usr", "/bin", "/sbin", "/Library/Frameworks", "/Library/Developer",
               "/Library/Preferences", "/Library/Keychains", "/Library/Security", "/Library/Apple",
               "/Applications/Xcode.app", "/opt/homebrew", "/usr/local", "/private/etc", "/private/var/db/timezone",
               "/private/var/db/dyld", "/private/var/db/xcode_select_link", "/private/var/select",
               "/private/var/folders", "/private/tmp", "/dev")


def program_paths() -> list[str]:
    """What this Python needs: the venv, the interpreter's install (also when it lives in the home
    folder: pyenv, uv), every import path, git and rg."""
    paths = {sys.prefix, sys.base_prefix, sys.exec_prefix, os.path.dirname(sys.executable)}
    paths.update(p for p in sys.path if p and os.path.isabs(p))
    paths.add(str(Path(__file__).resolve().parents[1]))   # mlhs's code (in the venv, where install.sh puts it)
    for tool in ("git", "rg"):
        found = shutil.which(tool)
        if found:
            paths.add(os.path.dirname(os.path.realpath(found)))
    return sorted({_real(p) for p in paths if p})


def profile(notes: str, home: str, config: str, project: str = "", user_home: str | None = None,
            tmp: str | None = None, extra_reads: list[str] | tuple = ()) -> str:
    home = _real(home)
    temps = sorted({_real(tmp or tempfile.gettempdir()), "/private/tmp", "/private/var/folders"})
    writable = [_real(notes), *temps]            # where it writes, and so where nothing may be run from
    # Of ~/.mlhs only what it writes while it runs: not its venv, its config or its commands
    own = [f"(subpath {_q(os.path.join(home, 'logs'))})", f"(literal {_q(os.path.join(home, 'history'))})",
           f"(literal {_q(os.path.join(home, 'web-hosts.txt'))})"]
    readable = sorted({_real(p) for p in (project, notes, home, config, *temps, *program_paths(), *extra_reads) if p})
    lines = [
        ";; mlhs: generated for one start; see src/mlhs/sandbox.py",
        "(version 1)",
        "(allow default)",
        ";; reading: only what mlhs works on and what its programs need; the names and sizes of other",
        ";; files (stat), not their contents",
        "(deny file-read*)",
        "(allow file-read-metadata)",
        '(allow file-read* (literal "/") (literal "/private") (literal "/private/var"))',
        "(allow file-read*",
        *(f"  (subpath {_q(p)})" for p in SYSTEM_READ),
        *(f"  (subpath {_q(p)})" for p in readable),
        ")",
        ";; writing: the project's notes, mlhs's logs and history, the temporary folders, the terminal",
        "(deny file-write*)",
        "(allow file-write*",
        *(f"  (subpath {_q(p)})" for p in writable),
        *(f"  {o}" for o in own),
        '  (literal "/dev/null") (literal "/dev/zero") (literal "/dev/tty") (literal "/dev/dtracehelper")',
        '  (regex #"^/dev/ttys[0-9]+$") (regex #"^/dev/fd/"))',
        ";; nothing it could have written may run",
        "(deny process-exec",
        *(f"  (subpath {_q(p)})" for p in writable),
        ")",
    ]
    return "\n".join(lines) + "\n"


def marker(home: Path) -> Path:
    return home / "sandbox-ok"


def tested(home: Path) -> bool:
    try:
        return marker(home).read_text().strip() == VERSION
    except OSError:
        return False


def wanted(mode: str, home: Path) -> tuple[bool, str]:
    """(run under Seatbelt, a note for the user or "")."""
    mode = (mode or "auto").lower()
    if mode == "off":
        return False, ""
    if not available():
        return (False, "sandbox: on, but Seatbelt exists only on macOS: running without it") if mode == "on" else (False, "")
    if mode == "on" or tested(home):
        return True, ""
    return False, "Seatbelt is available but not tested here yet: `mlhs sandbox test`, then it is used by itself"


def write_profile(text: str, home: Path) -> str:
    home.mkdir(parents=True, exist_ok=True)
    path = home / "sandbox.sb"
    path.write_text(text, encoding="utf-8")
    return str(path)


def command(profile_path: str, argv: list[str]) -> list[str]:
    return [SANDBOX_EXEC, "-f", profile_path, sys.executable, "-m", "mlhs", *argv]


def environment() -> dict:
    return {**os.environ, "MLHS_SANDBOXED": "1", "PYTHONDONTWRITEBYTECODE": "1"}


def enter(notes: str, home: Path, config: Path, argv: list[str], project: str = "",
          extra_reads: list[str] | tuple = ()) -> None:
    """Start mlhs again, under Seatbelt (never returns)."""
    path = write_profile(profile(notes, str(home), str(config), project, extra_reads=extra_reads), home)
    os.execve(SANDBOX_EXEC, command(path, argv), environment())


def inside() -> bool:
    return os.environ.get("MLHS_SANDBOXED") == "1"


# ---------------------------------------------------------------------------- the test

PROBE = r'''
import json, os, ssl, subprocess, sys, tempfile
notes, home, project, user = sys.argv[1:5]
out = {}
def write(path):
    try:
        with open(path, "w") as f: f.write("x")
        os.remove(path); return "allowed"
    except OSError as e: return "denied" if e.errno in (1, 13) else f"error {e.errno}"
def read(path):
    try:
        os.listdir(path); return "allowed"
    except FileNotFoundError: return "absent"
    except OSError as e: return "denied" if e.errno in (1, 13) else f"error {e.errno}"
out["write the notes"] = write(os.path.join(notes, ".mlhs-probe"))
try: os.makedirs(os.path.join(home, "logs"), exist_ok=True)
except OSError: pass
out["write ~/.mlhs/logs"] = write(os.path.join(home, "logs", ".probe"))
out["write ~/.mlhs/config.yaml"] = write(os.path.join(home, "config.yaml.probe"))
out["write the temporary folder"] = write(os.path.join(tempfile.gettempdir(), "mlhs-probe"))
out["write the project"] = write(os.path.join(project, ".mlhs-probe"))
out["write the home folder"] = write(os.path.join(user, ".mlhs-probe"))
out["read the home folder"] = read(user)
out["read ~/.ssh"] = read(os.path.join(user, ".ssh"))
other = next((os.path.join(user, n) for n in (".zshrc", ".bash_profile", ".gitconfig", ".profile", "Documents")
              if os.path.exists(os.path.join(user, n))), "")
def read_file(path):
    if not path: return "absent"
    try:
        if os.path.isdir(path): os.listdir(path)
        else: open(path).read(1)
        return "allowed"
    except OSError as e: return "denied" if e.errno in (1, 13) else f"error {e.errno}"
out["read other files of the home folder"] = read_file(other)
try:
    sys.path[:0] = []
    import mlhs.cli, mlhs.model, prompt_toolkit, rich, httpx, truststore, yaml
    mlhs.model.bridge_module()
    out["load mlhs"] = "allowed"
except Exception as e:
    out["load mlhs"] = f"error {type(e).__name__}: {e}"
router, proxy, ca = sys.argv[5], sys.argv[6], sys.argv[7]
if ca and ca != "off":
    try:
        import mlhs.network
        mlhs.network.describe_ca(ca); out["load the company's CA certificates"] = "allowed"
    except Exception as e:
        out["load the company's CA certificates"] = f"error {e}"
else:
    out["load the company's CA certificates"] = "absent"
if router:
    try:
        import httpx, truststore
        options = {"verify": truststore.SSLContext(ssl.PROTOCOL_TLS_CLIENT), "timeout": 20}
        if proxy: options["proxy"] = proxy
        httpx.get(router, **options)
        out["reach the router"] = "allowed"
    except Exception as e:
        out["reach the router"] = f"error {type(e).__name__}: {str(e)[:150]}"
else:
    out["reach the router"] = "absent"
import shutil
if shutil.which("rg"):
    r = subprocess.run(["rg", "--version"], capture_output=True, text=True)
    out["run rg"] = "allowed" if r.returncode == 0 else "denied"
else:
    out["run rg"] = "absent"
script = os.path.join(tempfile.gettempdir(), "mlhs-probe.sh")
try:
    with open(script, "w") as f: f.write("#!/bin/sh\necho ran\n")
    os.chmod(script, 0o755)
    r = subprocess.run([script], capture_output=True, text=True)
    out["run a program it wrote"] = "allowed" if r.stdout.strip() == "ran" else "denied"
except OSError as e:
    out["run a program it wrote"] = "denied" if e.errno in (1, 13) else f"error {e.errno}"
finally:
    try: os.remove(script)
    except OSError: pass
try:
    env = {**os.environ, "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull, "GIT_TERMINAL_PROMPT": "0"}
    r = subprocess.run(["git", "-C", project, "rev-parse", "--is-inside-work-tree"], capture_output=True,
                       text=True, timeout=30, env=env)
    said = (r.stderr.strip().splitlines() or [""])[0][:200]
    ok = r.returncode == 0 or "not a git repository" in said
    out["run git"] = "allowed" if ok else f"denied ({said or r.returncode})"
except OSError as e: out["run git"] = f"denied ({e})"
try:
    import truststore
    truststore.SSLContext(ssl.PROTOCOL_TLS_CLIENT); out["system certificates"] = "allowed"
except Exception as e: out["system certificates"] = f"error {e}"
print(json.dumps(out))
'''

EXPECTED = {"write the notes": "allowed", "write ~/.mlhs/logs": "allowed", "write ~/.mlhs/config.yaml": "denied", "write the temporary folder": "allowed",
            "write the project": "denied", "write the home folder": "denied", "read ~/.ssh": ("denied", "absent"),
            "read the home folder": "denied", "read other files of the home folder": ("denied", "absent"),
            "load mlhs": "allowed", "reach the router": ("allowed", "absent"), "run rg": ("allowed", "absent"),
            "run a program it wrote": "denied", "run git": "allowed", "system certificates": "allowed",
            "load the company's CA certificates": ("allowed", "absent")}


def reads_for(sandbox_reads, ca_certs: str) -> list[str]:
    """What the config adds to the readable folders: sandbox_reads, and the company's CA file or folder."""
    extra = [str(p) for p in sandbox_reads or ()]
    if ca_certs and ca_certs != "off":
        extra.append(os.path.expanduser(ca_certs))
    return extra


def test(notes: str, home: Path, config: Path, project: str, router: str = "", proxy: str = "",
         extra_reads: list[str] | tuple = (), ca: str = "") -> tuple[bool, list[str]]:
    """Run the probe under the profile; on success remember it (sandbox: auto uses it from then on)."""
    if not available():
        return False, ["Seatbelt (sandbox-exec) exists only on macOS"]
    import json
    path = write_profile(profile(notes, str(home), str(config), project, extra_reads=extra_reads), home)
    with tempfile.NamedTemporaryFile("w", suffix=".py", delete=False, dir=str(home)) as f:
        f.write(PROBE)
    try:
        r = subprocess.run([SANDBOX_EXEC, "-f", path, sys.executable, f.name, notes, str(home), project, str(Path.home()),
                            router, proxy, ca],
                           capture_output=True, text=True, timeout=120, env=environment())
    finally:
        os.remove(f.name)
    if r.returncode != 0 or not r.stdout.strip():
        return False, [f"the probe didn't run under Seatbelt: {r.stderr.strip()[-800:] or r.returncode}", *denials()]
    got = json.loads(r.stdout.strip().splitlines()[-1])
    rows, ok = [], True
    for what, want in EXPECTED.items():
        have = got.get(what, "?")
        good = have in want if isinstance(want, tuple) else have == want
        ok &= good
        rows.append(f"{'ok ' if good else 'BAD'}  {what}: {have}" + ("" if good else f" (expected {want})"))
    if ok:
        marker(home).write_text(VERSION + "\n")
    else:
        rows += denials()
    return ok, rows


def denials(minutes: int = 3, limit: int = 30) -> list[str]:
    """What Seatbelt refused lately (the system log): which paths to add to the profile, or to
    `sandbox_reads` in the config."""
    try:
        r = subprocess.run(["/usr/bin/log", "show", "--last", f"{minutes}m", "--style", "compact", "--predicate",
                            '(sender == "Sandbox" OR subsystem == "com.apple.sandbox.reporting" OR '
                            'eventMessage CONTAINS "Sandbox:") AND eventMessage CONTAINS "deny("'],
                           capture_output=True, text=True, timeout=90)
    except (OSError, subprocess.TimeoutExpired):
        return []
    seen, out = set(), []
    for line in r.stdout.splitlines():
        m = re.search(r"deny\(\d+\)\s+(\S+)\s+(.*)$", line)
        if m and re.search(r"\b(python[\d.]*|git|rg|xcrun|pbcopy)\(\d+\)", line, re.I):
            key = (m.group(1), m.group(2).strip())
            if key not in seen:
                seen.add(key)
                out.append(f"refused: {key[0]} {key[1]}")
    return (["What Seatbelt refused (send this, or add the folders to sandbox_reads in the config):"] + out[-limit:]
            if out else [])


def which(name: str) -> str | None:
    return shutil.which(name)
