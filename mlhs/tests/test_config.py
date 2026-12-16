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


def test_proxy_with_direct_hosts(tmp_path):
    f = tmp_path / "c.yaml"
    f.write_text("network: {proxy: 'http://127.0.0.1:3128', no_proxy: [corp, .internal.example], ca_certs: 'off'}\n")
    opts = client_options(load(f, env={}))
    assert opts["trust_env"] is False and opts["verify"] is True
    assert set(opts["mounts"]) == {"all://", "all://corp", "all://*.corp", "all://internal.example",
                                   "all://*.internal.example"}
    client = httpx.AsyncClient(**opts)
    assert client._transport_for_url(httpx.URL("https://jira.corp/x")) is opts["mounts"]["all://*.corp"]
    assert client._transport_for_url(httpx.URL("https://pypi.org/")) is opts["mounts"]["all://"]


def test_missing_ca_file_is_explained(tmp_path):
    f = tmp_path / "c.yaml"
    f.write_text(f"network: {{ca_certs: '{tmp_path}/nope.pem'}}\n")
    with pytest.raises(ConfigError, match="ca_certs"):
        client_options(load(f, env={}))
