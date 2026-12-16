"""`mlhs init`: the configuration by questions, never by editing the file.

Each question shows the current value (from ~/.mlhs/config.yaml, or the default): Enter keeps it,
an answer replaces it, "-" clears it. Tokens are typed hidden, and shown masked. The certificates,
the router, Jira and Confluence are tried as soon as they are given; when one fails, its values can
be typed again or kept as they are. Run again, it goes the same way with the values of the file;
what it doesn't ask (MODEL_PARAMS, focus, the web's hosts, no_proxy, sandbox_reads) stays as it is.

Stopped midway (Ctrl+C, a closed terminal), it continues where it stopped: every answer goes at
once into a draft next to the config (config.yaml.draft, 0600: it may hold tokens), and the next
`mlhs init` offers to replay those answers and ask only the rest. The draft goes once the config
is written.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Callable

import httpx

from .config import ConfigError, from_data, read_data, render
from .network import client_options, describe_ca

Ask = Callable[[str, str, bool], str]          # (question, the current value shown, secret) -> the answer
Say = Callable[[str], None]
CLEAR = "-"


def _mask(value: str) -> str:
    if not value:
        return ""
    return value[:3] + "…" + value[-2:] if len(value) > 8 else "…"


def _shown(value, secret: bool = False) -> str:
    if isinstance(value, list):
        value = ", ".join(str(v) for v in value)
    value = "" if value is None else str(value)
    return (_mask(value) if secret else value) or "none"


class Draft:
    """The answers given so far, kept as they are typed (so a stopped `mlhs init` can go on)."""

    def __init__(self, config: Path):
        self.path = config.with_name(config.name + ".draft")
        self.answers: dict[str, str] = {}

    def load(self) -> dict[str, str]:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        return {str(k): str(v) for k, v in (data.get("answers") or {}).items()}

    def record(self, key: str, answer: str) -> None:
        self.answers[key] = answer
        self.path.parent.mkdir(parents=True, exist_ok=True)
        os.chmod(self.path.parent, 0o700)
        tmp = self.path.with_name(self.path.name + ".tmp")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump({"answers": self.answers}, f)
        os.replace(tmp, self.path)

    def remove(self) -> None:
        try:
            self.path.unlink()
        except FileNotFoundError:
            pass


class Questions:
    """Each question has a key; an answer given before (replayed from the draft) isn't asked again."""

    def __init__(self, ask: Ask, say: Say, draft: Draft, replay: dict[str, str] | None = None):
        self.ask, self.say, self.draft = ask, say, draft
        self.replay = dict(replay or {})

    def _answer(self, key: str, question: str, shown: str, secret: bool) -> str:
        if key in self.replay:
            answer = self.replay.pop(key)
        else:
            answer = self.ask(question, shown, secret)
        self.draft.record(key, answer)
        return answer

    def text(self, key: str, question: str, current, secret: bool = False) -> str:
        answer = self._answer(key, question, _shown(current, secret), secret).strip()
        if answer == CLEAR:
            return ""
        return answer or ("" if current is None else str(current))

    def items(self, key: str, question: str, current: list) -> list[str]:
        answer = self._answer(key, question, _shown(current), False).strip()
        if answer == CLEAR:
            return []
        if not answer:
            return list(current or [])
        return [a.strip() for a in answer.split(",") if a.strip()]

    def number(self, key: str, question: str, current: int) -> int:
        n = 0
        while True:
            answer = self._answer(f"{key}#{n}", question, str(current), False).strip()
            n += 1
            if not answer:
                return current
            if answer.isdigit() and int(answer) > 0:
                return int(answer)
            self.say("  a whole number above 0, please")

    def yes(self, key: str, question: str, current: bool) -> bool:
        n = 0
        while True:
            answer = self._answer(f"{key}#{n}", question, "yes" if current else "no", False).strip().lower()
            n += 1
            if not answer:
                return current
            if answer in ("y", "yes", "д", "да"):
                return True
            if answer in ("n", "no", "н", "нет"):
                return False
            self.say("  yes or no, please")


def _models_url(url: str) -> str:
    base = url.rstrip("/")
    for suffix in ("/chat/completions", "/responses", "/completions"):
        if base.endswith(suffix):
            base = base[: -len(suffix)]
    return base + "/models"


class Checks:
    """Trying what was typed, through the proxy and with the certificates just given."""

    def __init__(self, values: dict, transport: httpx.BaseTransport | None = None):
        options = {"transport": transport} if transport else client_options(from_data(values, env={}), sync=True)
        self.client = httpx.Client(timeout=20, follow_redirects=False, **options)

    def close(self) -> None:
        self.client.close()

    def _get(self, url: str, headers: dict) -> httpx.Response:
        return self.client.get(url, headers={"Accept": "application/json", "User-Agent": "mlhs/1.0", **headers})

    def router(self, url: str, key: str) -> tuple[bool, str, list[str]]:
        try:
            r = self._get(_models_url(url), {"Authorization": f"Bearer {key}"} if key else {})
        except httpx.HTTPError as e:
            return False, f"no connection: {e}", []
        if r.status_code in (401, 403):
            return False, f"the router refused the key (HTTP {r.status_code})", []
        if r.status_code != 200:
            return False, f"HTTP {r.status_code} from {_models_url(url)}", []
        try:
            ids = [m.get("id") for m in (r.json().get("data") or []) if isinstance(m, dict) and m.get("id")]
        except (ValueError, AttributeError):
            ids = []
        return True, f"the router answers ({len(ids)} models)", ids

    def service(self, name: str, url: str, token: str, path: str) -> tuple[bool, str]:
        from .services.rest import auth_header
        try:
            r = self._get(url.rstrip("/") + path, {"Authorization": auth_header(token)} if token else {})
        except httpx.HTTPError as e:
            return False, f"no connection: {e} (VPN? the proxy?)"
        if r.status_code == 200:
            try:
                who = r.json().get("displayName") or r.json().get("name") or ""
            except (ValueError, AttributeError):
                who = ""
            return True, f"{name} answers" + (f", logged in as {who}" if who else "")
        if r.is_redirect:
            return False, f"{name} redirects to {r.headers.get('location', '?')}: a login page? check the URL"
        if r.status_code == 401:
            return False, f"{name} didn't accept the token"
        return False, f"HTTP {r.status_code} from {name}"


def run(path: Path, ask: Ask, say: Say, check: bool = True,
        transport: httpx.BaseTransport | None = None) -> Path:
    data = read_data(path)
    values = {k: (dict(v) if isinstance(v, dict) else v) for k, v in data.items()}
    for section in ("model", "workspace", "jira", "confluence", "web", "network"):
        values.setdefault(section, {})
        if not isinstance(values[section], dict):
            raise ConfigError(f"{section} in {path} must be a map")
    draft = Draft(path)
    earlier = draft.load()
    replay: dict[str, str] = {}
    if earlier:
        go_on = ask(f"An earlier `mlhs init` stopped after {len(earlier)} answer(s). Continue where it stopped?",
                    "yes", False).strip().lower()
        if go_on in ("", "y", "yes", "д", "да"):
            replay = earlier
    q = Questions(ask, say, draft, replay)
    draft.remove()
    say(f"mlhs settings, into {path}.\nEnter keeps the value shown as 'now', a new one replaces it, '-' clears it.")

    say("\nNetwork")
    net = values["network"]
    net["proxy"] = q.text("network.proxy", "A proxy for what goes outside the company network (e.g. "
                          "http://127.0.0.1:3128); internal hosts are always reached directly", net.get("proxy", ""))
    n = 0
    while True:
        net["ca_certs"] = q.text(f"network.ca_certs#{n}", "Your company's CA certificates: a .crt/.pem file or a "
                                 "folder of them (none = the system's certificates; 'off' = only the public CAs)",
                                 net.get("ca_certs", ""))
        try:
            say(f"  ok: {describe_ca(net['ca_certs'])}")
            break
        except ConfigError as e:
            say(f"  failed: {e}")
            if not q.yes(f"network.ca_certs.again#{n}", "Type it again?", True):
                break
        n += 1

    checks = Checks(values, transport) if check else None
    try:
        say("\nThe model's router (OpenAI-compatible)")
        model = values["model"]
        n = 0
        while True:
            model["url"] = q.text(f"model.url#{n}", "Its URL (…/v1, or a full …/chat/completions)", model.get("url", ""))
            model["key"] = q.text(f"model.key#{n}", "Its API key", model.get("key", ""), secret=True)
            if not model["url"] or checks is None:
                ids = []
                break
            ok, said, ids = checks.router(model["url"], model["key"])
            say(f"  {'ok' if ok else 'failed'}: {said}")
            if ok or not q.yes(f"model.again#{n}", "Type them again?", True):
                break
            n += 1
        if ids:
            say("  its models: " + ", ".join(ids[:40]) + (f" and {len(ids) - 40} more" if len(ids) > 40 else ""))
        current = model.get("list") or []
        known = {m.get("id"): m for m in current if isinstance(m, dict)}
        chosen = q.items("model.list", "The models mlhs may use (comma separated; the first is the default)",
                         [m.get("id") for m in current if isinstance(m, dict)] or ids[:1])
        model["list"] = []
        for mid in chosen:
            old = known.get(mid, {})
            window = q.number(f"model.{mid}.window", f"  {mid}: its context window in tokens",
                              int(old.get("contextWindow") or 131072))
            reply = q.number(f"model.{mid}.reply", f"  {mid}: the most tokens of one reply",
                             int(old.get("maxTokens") or 32768))
            model["list"].append({"id": mid, "contextWindow": window, "maxTokens": reply})
        shown = from_data({**values, "model": {**model, "list": model["list"]}}, env={})
        for m in shown.models:
            params = shown.params_for(m.id)
            say(f"  {m.id} is asked with: " + (", ".join(f"{k} {v}" for k, v in params.items())
                                               or "the router's defaults (no MODEL_PARAMS match it)"))
        default = model.get("default") if model.get("default") in chosen else (chosen[0] if chosen else "")
        model["default"] = q.text("model.default", "The model it starts with", default) if len(chosen) > 1 else default

        say("\nWhere the work goes")
        ws = values["workspace"]
        ws["projects"] = q.text("workspace.projects", "The folder of your projects (a project maps to "
                                "<notes>/<its path below it>)", ws.get("projects") or "~/Projects")
        ws["notes"] = q.text("workspace.notes", "The notes folder (tasks, reports, memory; outside the repositories)",
                             ws.get("notes") or "~/mlhs_workspace")
        if not os.path.isdir(os.path.expanduser(ws["projects"])):
            say(f"  note: {ws['projects']} doesn't exist (yet)")

        for name, section, probe in (("Jira", "jira", "/rest/api/2/myself"),
                                     ("Confluence", "confluence", "/rest/api/user/current")):
            say(f"\n{name} (read-only; none = no {name} tools)")
            sec = values[section]
            n = 0
            while True:
                sec["url"] = q.text(f"{section}.url#{n}", f"{name}'s URL (e.g. https://{section}.corp)", sec.get("url", ""))
                if not sec["url"]:
                    sec["token"] = ""
                    break
                sec["token"] = q.text(f"{section}.token#{n}", "A personal access token ('email:api-token' on "
                                      "Atlassian Cloud)", sec.get("token", ""), secret=True)
                if checks is None:
                    break
                ok, said = checks.service(name, sec["url"], sec["token"], probe)
                say(f"  {'ok' if ok else 'failed'}: {said}")
                if ok or not q.yes(f"{section}.again#{n}", "Type them again?", True):
                    break
                n += 1

        say("\nThe web")
        web = values["web"]
        web["enabled"] = q.yes("web.enabled", "web_search and web_fetch, each request with your approval",
                               web.get("enabled", True) is not False)
        if web["enabled"]:
            web["searxng"] = q.text("web.searxng", "A SearXNG instance for searching (none = DuckDuckGo)",
                                    web.get("searxng", ""))
    finally:
        if checks is not None:
            checks.close()

    from_data(values, env={})                       # what can't load isn't written
    path.parent.mkdir(parents=True, exist_ok=True)
    os.chmod(path.parent, 0o700)
    if path.exists():
        import shutil
        shutil.copy2(path, path.with_suffix(".yaml.bak"))
    tmp = path.with_suffix(".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(render(values))
    os.replace(tmp, path)
    draft.remove()
    say(f"\nwrote {path} (readable only by you). `mlhs init` again changes it the same way.")
    return path


def terminal_ask(question: str, shown: str, secret: bool) -> str:
    """The question, the current value under it, the answer on a line of its own:
        Its URL (…/v1, or a full …/chat/completions)
          now: https://router.corp/v1
          > _
    """
    import shutil
    import textwrap

    from prompt_toolkit import prompt
    width = max(40, min(shutil.get_terminal_size((100, 24)).columns, 100) - 2)
    print(textwrap.fill(question, width=width, subsequent_indent="  "))
    print(f"  now: {shown}")
    return prompt("  > ", is_password=secret)
