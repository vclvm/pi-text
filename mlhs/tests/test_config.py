from pathlib import Path

import httpx
import pytest
import yaml

from mlhs.config import ConfigError, describe, load, render
from mlhs.network import client_options

def test_the_template_with_defaults_loads(tmp_path):
    path = tmp_path / "config.yaml"
    path.write_text(render({}))
    text = path.read_text()
    assert "model:" in text and "# " in text and "focus:" in text and "sandbox: " in text
    cfg = load(path, env={})
    assert cfg.notes_root == "~/mlhs_workspace" and cfg.budget == 80 and cfg.sandbox == "auto"
    assert cfg.web["enabled"] is True and yaml.safe_load(text)["web"]["max_chars"] == 20000


def test_environment_wins_over_the_file(tmp_path):
    f = tmp_path / "c.yaml"
    f.write_text("model: {url: 'http://r/v1', key: from-file}\n")
    f.chmod(0o600)
    assert load(f, env={}).key == "from-file" and load(f, env={}).sources["model"] == "config"
    assert load(f, env={"MLHS_MODEL_KEY": "from-env"}).key == "from-env"


def test_tokens_readable_by_others_are_refused(tmp_path):
    f = tmp_path / "c.yaml"
    f.write_text("jira: {url: 'https://j', token: abc}\n")
    f.chmod(0o644)
    with pytest.raises(ConfigError, match="chmod 600"):
        load(f, env={})
    f.write_text("jira: {url: 'https://j', token: ''}\n")     # no token in it: fine
    load(f, env={})


def test_show_masks_tokens(tmp_path):
    f = tmp_path / "c.yaml"
    f.write_text("jira: {token: very-secret-token}\n")
    f.chmod(0o600)
    out = describe(load(f, env={}))
    assert "very-secret-token" not in out and "ver…en from config" in out


def test_bad_config_is_explained(tmp_path):
    f = tmp_path / "c.yaml"
    f.write_text("model: {list: [{contextWindow: 1}]}\n")
    with pytest.raises(ConfigError, match="needs an id"):
        load(f, env={})
    f.write_text("network: {no_proxy: corp}\n")
    with pytest.raises(ConfigError, match="no_proxy"):
        load(f, env={})


def test_internal_hosts_go_directly_the_rest_through_the_proxy():
    from mlhs.network import ProxyTransport, Route
    table = {"jira.corp": ["10.20.0.5"], "pypi.org": ["151.101.0.223"], "vpn.corp": ["100.64.1.2"],
             "mixed.example": ["151.101.0.1", "192.168.1.9"]}
    route = Route(no_proxy=["special.example"], resolver=lambda h: table.get(h, []))
    assert route.direct("jira.corp") and route.direct("vpn.corp") and route.direct("mixed.example")
    assert not route.direct("pypi.org")
    assert not route.direct("unknown.example")                     # the Mac can't resolve it: the proxy can
    assert route.direct("intranet") and route.direct("localhost") and route.direct("10.1.2.3")
    assert route.direct("api.special.example") and not route.direct("8.8.8.8")
    seen = []
    transport = ProxyTransport("http://127.0.0.1:3128", True, route)
    transport.plain = httpx.MockTransport(lambda r: seen.append(("direct", r.url.host)) or httpx.Response(200))
    transport.proxied = httpx.MockTransport(lambda r: seen.append(("proxy", r.url.host)) or httpx.Response(200))
    client = httpx.Client(transport=transport)
    client.get("https://jira.corp/x")
    client.get("https://pypi.org/simple")
    assert seen == [("direct", "jira.corp"), ("proxy", "pypi.org")]


def test_proxy_options(tmp_path):
    f = tmp_path / "c.yaml"
    f.write_text("network: {proxy: 'http://127.0.0.1:3128', ca_certs: 'off'}\n")
    opts = client_options(load(f, env={}), sync=True)
    assert opts["trust_env"] is False and opts["verify"] is True
    from mlhs.network import ProxyTransport
    assert isinstance(opts["transport"], ProxyTransport)


def test_missing_ca_file_is_explained(tmp_path):
    f = tmp_path / "c.yaml"
    f.write_text(f"network: {{ca_certs: '{tmp_path}/nope.pem'}}\n")
    with pytest.raises(ConfigError, match="ca_certs"):
        client_options(load(f, env={}))


def test_recommended_params_unless_the_config_says_otherwise(tmp_path):
    f = tmp_path / "c.yaml"
    f.write_text("model: {list: [{id: glm-latest}, {id: qwen-latest}, {id: mistral}]}\n")
    cfg = load(f, env={})
    assert cfg.params_for("glm-latest") == {"temperature": 1.0, "top_p": 0.95, "reasoning_effort": "high",
                                            "keep_thinking": "field"}
    assert cfg.params_for("qwen-latest")["top_k"] == 20 and cfg.params_for("mistral") == {}
    f.write_text("model: {list: [{id: glm-latest}]}\n"
                 "bridge: {MODEL_PARAMS: {'glm*': {temperature: 0.6}, 'glm-latest': {reasoning_effort: max}}}\n")
    cfg = load(f, env={})
    assert cfg.params_for("glm-latest") == {"temperature": 0.6, "reasoning_effort": "max"}
    assert "glm-latest: temperature 0.6, reasoning_effort max" in describe(cfg)
