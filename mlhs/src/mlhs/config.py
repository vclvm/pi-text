"""mlhs's configuration: ~/.mlhs/config.yaml (MLHS_CONFIG overrides the path), then environment.
`mlhs init` writes it by questions (setup.py); `render` below is the file with every key explained.
The tokens are in it too, so it must be readable only by you (0600); secrets.py. TEMPLATE below is
the file with every key.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from pathlib import Path

import yaml

from . import secrets

HOME = Path(os.environ.get("MLHS_HOME", "~/.mlhs")).expanduser()


# Request fields per model family, sent unless the config's bridge.MODEL_PARAMS says otherwise (an
# entry of the same pattern there replaces one of these; a later entry wins where both match). The
# sampling values are the ones the model makers recommend for their thinking mode; without them a
# router's defaults apply, and thinking models wander. keep_thinking: the model's own thinking of the
# current run goes back to it (as reasoning_content), so it doesn't redo its analysis at every step.
DEFAULT_MODEL_PARAMS = {
    "glm*": {"temperature": 1.0, "top_p": 0.95, "reasoning_effort": "high", "keep_thinking": "field"},
    "qwen*": {"temperature": 1.0, "top_p": 0.95, "top_k": 20, "min_p": 0, "presence_penalty": 0,
              "keep_thinking": "field"},
    "gemma*": {"temperature": 1.0, "top_p": 0.95, "top_k": 64, "keep_thinking": "off"},
}


class ConfigError(Exception):
    pass


@dataclass
class ModelInfo:
    id: str
    context_window: int = 131072
    max_tokens: int = 32768


@dataclass
class Config:
    url: str = ""
    key: str = ""
    api: str = ""
    models: list[ModelInfo] = field(default_factory=list)
    default_model: str = ""
    bridge: dict = field(default_factory=dict)
    notes_root: str = "~/mlhs_workspace"
    projects_root: str = "~/Projects"
    jira_url: str = ""
    jira_token: str = ""
    confluence_url: str = ""
    confluence_token: str = ""
    web: dict = field(default_factory=dict)
    proxy: str = ""
    no_proxy: list[str] = field(default_factory=list)
    ca_certs: str = ""
    budget: int = 80
    checkpoint: int = 8
    verify: bool = True
    critic: bool = True
    sandbox: str = "auto"
    sandbox_reads: list[str] = field(default_factory=list)
    sources: dict = field(default_factory=dict)      # token name → env|config|""
    path: Path | None = None
    home: Path = HOME

    def model(self, model_id: str = "") -> ModelInfo:
        wanted = model_id or self.default_model
        for m in self.models:
            if m.id == wanted:
                return m
        if wanted:
            if model_id:
                raise ConfigError(f"model {wanted!r} is not in model.list of the config")
            return ModelInfo(wanted)
        if self.models:
            return self.models[0]
        raise ConfigError("no model: set model.default or model.list in the config")

    def model_params(self) -> dict:
        """MODEL_PARAMS as sent: the defaults, then the config's (its entries win)."""
        own = self.bridge.get("MODEL_PARAMS") or {}
        if not isinstance(own, dict):
            raise ConfigError("bridge.MODEL_PARAMS must be a map: model id or glob → request fields")
        return {**DEFAULT_MODEL_PARAMS, **own}

    def params_for(self, model_id: str) -> dict:
        """The request fields one model gets (as the bridge merges them: every matching entry, in order)."""
        import fnmatch
        merged: dict = {}
        for pattern, params in self.model_params().items():
            if pattern == model_id or fnmatch.fnmatchcase(model_id, pattern):
                merged.update(params)
        return merged

    def bridge_env(self) -> dict[str, str]:
        """The environment the bridge's Settings.from_env() reads."""
        env = {k: json.dumps(v) if isinstance(v, (dict, list)) else str(v) for k, v in self.bridge.items()}
        env["MODEL_PARAMS"] = json.dumps(self.model_params())
        env["PI_TEXT_URL"] = self.url
        env["PI_TEXT_KEY"] = self.key
        if self.api:
            env["PI_TEXT_API"] = self.api
        env.setdefault("TRACE", str(self.home / "logs" / "trace.log"))
        if env["TRACE"] == "-":                       # "-" is a server's stderr: mlhs draws on the terminal
            env["TRACE"] = str(self.home / "logs" / "trace.log")
        env.setdefault("PROTOCOL_TAG", "mlhs_tool_call")
        return env


def _str(value, name: str) -> str:
    if value is None:
        return ""
    if not isinstance(value, (str, int, float)):
        raise ConfigError(f"{name} must be a string")
    return str(value)


def _choice(value, choices: tuple, name: str) -> str:
    if value in (None, ""):
        return choices[0]
    if value is True or value is False:            # YAML reads on/off as booleans
        value = "on" if value else "off"
    if str(value) not in choices:
        raise ConfigError(f"{name} must be one of {', '.join(choices)}")
    return str(value)


def _bool(value, default: bool, name: str) -> bool:
    if value in (None, ""):
        return default
    if not isinstance(value, bool):
        raise ConfigError(f"{name} must be true or false")
    return value


def _int(value, default: int, name: str) -> int:
    if value in (None, ""):
        return default
    try:
        n = int(value)
    except (TypeError, ValueError):
        raise ConfigError(f"{name} must be a whole number") from None
    if n < 1:
        raise ConfigError(f"{name} must be above 0")
    return n


def _map(data: dict, key: str) -> dict:
    value = data.get(key) or {}
    if not isinstance(value, dict):
        raise ConfigError(f"{key} must be a map")
    return value


def _hosts(value, name: str) -> list[str]:
    if value in (None, ""):
        return []
    if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
        raise ConfigError(f"{name} must be a list of host names")
    return value


def config_path(path: str | Path | None = None, env: dict | None = None) -> Path:
    env = os.environ if env is None else env
    return Path(path or env.get("MLHS_CONFIG") or HOME / "config.yaml").expanduser()


def check_private(path: Path, data: dict) -> None:
    """A config that others can read may give its tokens away: refused, with the fix."""
    mode = path.stat().st_mode & 0o777
    tokens = [(data.get(s) or {}).get(k) if isinstance(data.get(s), dict) else None
              for s, k in (("model", "key"), ("jira", "token"), ("confluence", "token"))]
    if mode & 0o077 and any(tokens):
        raise ConfigError(f"{path} holds tokens but others can read it ({oct(mode)[2:]}): chmod 600 {path}")


def read_data(path: Path) -> dict:
    """The file's contents as a map ({} if there is none), refused when others can read its tokens."""
    if not path.exists():
        return {}
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except yaml.YAMLError as e:
        raise ConfigError(f"{path}: {e}") from None
    if not isinstance(data, dict):
        raise ConfigError(f"{path} must be a map")
    check_private(path, data)
    return data


def load(path: str | Path | None = None, env: dict | None = None) -> Config:
    env = os.environ if env is None else env
    path = config_path(path, env)
    return from_data(read_data(path), env, path)


def from_data(data: dict, env: dict | None = None, path: Path | None = None) -> Config:
    env = os.environ if env is None else env
    model, ws, jira, confluence, net = (_map(data, k) for k in ("model", "workspace", "jira", "confluence", "network"))
    models = []
    for i, m in enumerate(model.get("list") or []):
        if not isinstance(m, dict) or not m.get("id"):
            raise ConfigError(f"model.list[{i}] needs an id")
        try:
            models.append(ModelInfo(str(m["id"]), int(m.get("contextWindow") or 131072),
                                    int(m.get("maxTokens") or 32768)))
        except (TypeError, ValueError):
            raise ConfigError(f"model.list[{i}]: contextWindow and maxTokens must be whole numbers") from None
    bridge = _map(data, "bridge")
    key, key_from = secrets.resolve("model", _str(model.get("key"), "model.key"), env)
    jira_token, jira_from = secrets.resolve("jira", _str(jira.get("token"), "jira.token"), env)
    conf_token, conf_from = secrets.resolve("confluence", _str(confluence.get("token"), "confluence.token"), env)
    return Config(
        url=_str(env.get("MLHS_MODEL_URL") or model.get("url"), "model.url"),
        key=key,
        api=_str(model.get("api"), "model.api"),
        models=models,
        default_model=_str(env.get("MLHS_MODEL") or model.get("default"), "model.default"),
        bridge=bridge,
        notes_root=_str(ws.get("notes"), "workspace.notes") or "~/mlhs_workspace",
        projects_root=_str(ws.get("projects"), "workspace.projects") or "~/Projects",
        jira_url=_str(env.get("MLHS_JIRA_URL") or jira.get("url"), "jira.url"),
        jira_token=jira_token,
        confluence_url=_str(env.get("MLHS_CONFLUENCE_URL") or confluence.get("url"), "confluence.url"),
        confluence_token=conf_token,
        web=_map(data, "web"),
        proxy=_str(net.get("proxy"), "network.proxy"),
        no_proxy=_hosts(net.get("no_proxy"), "network.no_proxy"),
        ca_certs=_str(net.get("ca_certs"), "network.ca_certs"),
        budget=_int(_map(data, "focus").get("budget"), 80, "focus.budget"),
        checkpoint=_int(_map(data, "focus").get("checkpoint"), 8, "focus.checkpoint"),
        verify=_bool(_map(data, "focus").get("verify"), True, "focus.verify"),
        sandbox=_choice(data.get("sandbox"), ("auto", "on", "off"), "sandbox"),
        sandbox_reads=[os.path.expanduser(p) for p in _hosts(data.get("sandbox_reads"), "sandbox_reads")],
        critic=_bool(_map(data, "focus").get("critic"), True, "focus.critic"),
        sources={"model": key_from, "jira": jira_from, "confluence": conf_from},
        path=path,
    )


# ---------------------------------------------------------------------------- the file

TEMPLATE = """\
# mlhs's configuration. It holds tokens: keep it readable only by you (chmod 600; mlhs refuses it
# otherwise). In CI, MLHS_MODEL_KEY / MLHS_JIRA_TOKEN / MLHS_CONFLUENCE_TOKEN in the environment
# take the place of the tokens here. `mlhs config show` shows what mlhs uses.

model:
  # The router's OpenAI-compatible API: a base URL ending in /v1, or a full endpoint
  url: {url}
  # chat or responses; "" = from the URL
  api: {api}
  # Its API key, sent as "Authorization: Bearer <key>"
  key: {key}
  # The model mlhs starts with; "" = the first of the list. /model switches.
  default: {default}
  # contextWindow: the model's context in tokens (compaction starts near it);
  # maxTokens: the most tokens of one reply
  list: {models}

# The bridge's variables (bridge.py, Settings.from_env): request fields per model, the finish
# check, rate limits, recovery. E.g. MODEL_PARAMS: {{ "glm*": {{ reasoning_effort: high }} }}
bridge: {bridge}

workspace:
  # Notes, tasks and reports of each project (outside the repositories)
  notes: {notes}
  # Projects map to <notes>/<their path below this folder>
  projects: {projects}

# "" = no Jira / Confluence tools
# token: a personal access token, used read-only (GET)
jira:
  url: {jira}
  token: {jira_token}
confluence:
  url: {confluence}
  token: {confluence_token}

web:
  # web_search and web_fetch; false = no web tools
  enabled: {web_enabled}
  # A SearXNG instance for web_search; "" = DuckDuckGo
  searxng: {searxng}
  # The most characters web_fetch returns of one page
  max_chars: {max_chars}
  # Fetched without asking; never fetched (a name covers its subdomains)
  trusted_hosts: {trusted}
  deny: {deny}

# Seatbelt on macOS: mlhs may write only the project's notes (and its logs), can't read ~/.ssh and
# the like, can't run what it wrote. auto = once `mlhs sandbox test` passed on this Mac; on; off
sandbox: {sandbox}
# Folders Seatbelt lets mlhs read besides the project, its notes, ~/.mlhs, the checkout, Python, git
# and the system (only if `mlhs sandbox test` says something is refused)
sandbox_reads: {sandbox_reads}

focus:
  # Tool calls a case (/investigate, /review) may make before it is told to write the report;
  # interactive, you may give it more
  budget: {budget}
  # Tool calls without new evidence before a checkpoint; at twice that, you are asked
  checkpoint: {checkpoint}
  # Before a case's run ends, check what its report cites (files and lines exist, Jira keys were read)
  verify: {verify}
  # Then one request with a fresh context: does the report answer the question asked?
  critic: {critic}

network:
  # A proxy for everything mlhs sends (router, Jira, Confluence, web), e.g. http://127.0.0.1:3128;
  # "" = the HTTPS_PROXY environment, or direct
  proxy: {proxy}
  # Hosts reached directly although proxy is set (subdomains included)
  no_proxy: {no_proxy}
  # Certificates trusted for HTTPS: "" = the system's (on macOS the Keychain, where your IT installs
  # your company's CA), a PEM file's path, or off = only the public CAs bundled with Python
  ca_certs: {ca_certs}
"""


def _flow(value) -> str:
    if value in (None, ""):
        return '""'
    if isinstance(value, str):
        return json.dumps(value, ensure_ascii=False)       # a JSON string is a YAML string
    return yaml.safe_dump(value, default_flow_style=True, allow_unicode=True, sort_keys=False,
                          width=100000).strip()


def render(values: dict) -> str:
    """The config file with `values` (a dict shaped like the file) filled in."""
    def get(section, key, default=""):
        return (values.get(section) or {}).get(key, default)
    models = get("model", "list", [])
    return TEMPLATE.format(
        url=_flow(get("model", "url")), key=_flow(get("model", "key")), api=_flow(get("model", "api")),
        jira_token=_flow(get("jira", "token")), confluence_token=_flow(get("confluence", "token")),
        default=_flow(get("model", "default")),
        models=_flow(models) if models else "[]",
        bridge=_flow(values.get("bridge") or {}) if values.get("bridge") else "{}",
        notes=_flow(get("workspace", "notes", "~/mlhs_workspace")),
        projects=_flow(get("workspace", "projects", "~/Projects")),
        jira=_flow(get("jira", "url")), confluence=_flow(get("confluence", "url")),
        searxng=_flow(get("web", "searxng")), web_enabled=str(get("web", "enabled", True)).lower(), max_chars=get("web", "max_chars", 20000),
        trusted=_flow(get("web", "trusted_hosts", [])) or "[]", deny=_flow(get("web", "deny", [])) or "[]",
        proxy=_flow(get("network", "proxy")), no_proxy=_flow(get("network", "no_proxy", [])) or "[]",
        ca_certs=_flow(get("network", "ca_certs")),
        sandbox=_flow(str(values.get("sandbox") or "auto")),
        sandbox_reads=_flow(values.get("sandbox_reads") or []) if values.get("sandbox_reads") else "[]",
        budget=get("focus", "budget", 80), checkpoint=get("focus", "checkpoint", 8),
        verify=str(get("focus", "verify", True)).lower(), critic=str(get("focus", "critic", True)).lower(),
    )


# ---------------------------------------------------------------------------- show, init

def _mask(value: str) -> str:
    return "" if not value else (value[:3] + "…" + value[-2:] if len(value) > 8 else "…")


def describe(cfg: Config) -> str:
    params = [f"            {m.id}: " + (", ".join(f"{k} {v}" for k, v in cfg.params_for(m.id).items()) or "the router's defaults")
              for m in cfg.models]
    lines = [f"config      {cfg.path}{'' if cfg.path and cfg.path.exists() else ' (missing: mlhs init)'}",
             f"router      {cfg.url or '(not set)'}",
             f"models      {', '.join(m.id for m in cfg.models) or '(none)'}; default {cfg.default_model or '(first)'}",
             *params,
             f"workspace   {cfg.notes_root} (projects: {cfg.projects_root})",
             f"jira        {cfg.jira_url or '(off)'}",
             f"confluence  {cfg.confluence_url or '(off)'}",
             f"proxy       {cfg.proxy or '(environment or direct)'}"
             + (f", direct: {', '.join(cfg.no_proxy)}" if cfg.no_proxy else ""),
             f"ca_certs    {cfg.ca_certs or '(system)'}"]
    for name, value in (("model", cfg.key), ("jira", cfg.jira_token), ("confluence", cfg.confluence_token)):
        where = cfg.sources.get(name) or ""
        lines.append(f"token {name:<11}{_mask(value) + ' from ' + where if value else '(none)'}")
    return "\n".join(lines)
