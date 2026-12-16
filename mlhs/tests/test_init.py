import httpx
import pytest
import yaml

from mlhs.config import load
from mlhs.setup import run


class Answers:
    def __init__(self, *answers):
        self.answers, self.asked = list(answers), []

    def __call__(self, question, shown, secret):
        self.asked.append((question, shown, secret))
        if not self.answers:
            raise AssertionError(f"no answer for: {question} [{shown}]")
        return self.answers.pop(0)


def server(request: httpx.Request) -> httpx.Response:
    auth = request.headers.get("authorization", "")
    if request.url.path == "/v1/models":
        if auth != "Bearer sk-good":
            return httpx.Response(401)
        return httpx.Response(200, json={"data": [{"id": "glm-latest"}, {"id": "qwen3"}]})
    if request.url.path == "/rest/api/2/myself":
        return httpx.Response(200, json={"displayName": "Ann"}) if auth == "Bearer pat" else httpx.Response(401)
    if request.url.path == "/wiki/rest/api/user/current":
        return httpx.Response(302, headers={"location": "https://sso.corp/login"})
    return httpx.Response(404)


TRANSPORT = httpx.MockTransport(server)

FIRST = [
    "http://127.0.0.1:3128", "",                                  # network: proxy, certificates (the system's)
    "https://router.corp/v1", "sk-bad",                           # router, a wrong key
    "", "https://router.corp/v1", "sk-good",                      # "type again?" yes; then the right one
    "glm-latest, qwen3", "200000", "32768", "", "",               # models; their windows and replies
    "glm-latest",                                                 # the default
    "", "",                                                       # projects, notes: the defaults
    "https://jira.corp", "pat",                                   # Jira: ok
    "https://wiki.corp/wiki", "me@corp:api", "no",                # Confluence: fails (a login page), keep it
    "", "",                                                       # the web: on, DuckDuckGo
]


def test_first_run_asks_everything_and_checks(tmp_path):
    path = tmp_path / "mlhs" / "config.yaml"
    said = []
    ask = Answers(*FIRST)
    run(path, ask, said.append, transport=TRANSPORT)
    assert not ask.answers
    cfg = load(path, env={})
    assert cfg.proxy == "http://127.0.0.1:3128" and cfg.no_proxy == []
    assert cfg.url == "https://router.corp/v1" and cfg.key == "sk-good"
    assert [(m.id, m.context_window, m.max_tokens) for m in cfg.models] == [("glm-latest", 200000, 32768),
                                                                            ("qwen3", 131072, 32768)]
    assert cfg.default_model == "glm-latest" and cfg.projects_root == "~/Projects"
    assert cfg.jira_url == "https://jira.corp" and cfg.jira_token == "pat"
    assert cfg.confluence_token == "me@corp:api" and cfg.web["enabled"] is True
    text = "\n".join(said)
    assert "failed: the router refused the key (HTTP 401)" in text and "its models: glm-latest, qwen3" in text
    assert "Jira answers, logged in as Ann" in text and "redirects to https://sso.corp/login" in text
    assert oct(path.stat().st_mode)[-3:] == "600"
    assert [s for q, s, secret in ask.asked if secret] == ["none", "…", "none", "none"]   # masked, hidden


def test_again_enter_keeps_everything_and_what_it_doesnt_ask(tmp_path):
    path = tmp_path / "config.yaml"
    run(path, Answers(*FIRST), lambda s: None, transport=TRANSPORT)
    data = yaml.safe_load(path.read_text())
    data["bridge"] = {"MODEL_PARAMS": {"glm*": {"reasoning_effort": "high"}}}
    data["focus"] = {"budget": 120}
    data["web"]["trusted_hosts"] = ["docs.spring.io"]
    path.write_text(yaml.safe_dump(data))
    path.chmod(0o600)
    before = load(path, env={})
    ask = Answers(*([""] * 40))
    run(path, ask, lambda s: None, check=False)
    after = load(path, env={})
    for field in ("url", "key", "proxy", "no_proxy", "jira_url", "jira_token", "confluence_url", "confluence_token",
                  "default_model", "notes_root", "projects_root"):
        assert getattr(after, field) == getattr(before, field), field
    assert [m.id for m in after.models] == ["glm-latest", "qwen3"]
    assert after.bridge == {"MODEL_PARAMS": {"glm*": {"reasoning_effort": "high"}}}
    assert after.budget == 120 and after.web["trusted_hosts"] == ["docs.spring.io"]
    shown = dict((q, s) for q, s, _ in ask.asked)
    assert shown["Its URL (…/v1, or a full …/chat/completions)"] == "https://router.corp/v1"
    assert (tmp_path / "config.yaml.bak").exists()


def test_a_dash_clears(tmp_path):
    path = tmp_path / "config.yaml"
    run(path, Answers(*FIRST), lambda s: None, transport=TRANSPORT)
    # network 2, router 2, models 1 + 2×2 + the default, folders 2: 12; Jira's URL cleared (no token
    # asked then); Confluence's URL and token, the web's two: 4
    answers = [""] * 12 + ["-"] + [""] * 4
    run(path, Answers(*answers), lambda s: None, check=False)
    cfg = load(path, env={})
    assert cfg.jira_url == "" and cfg.jira_token == "" and cfg.confluence_url == "https://wiki.corp/wiki"


def test_nothing_written_when_stopped(tmp_path):
    path = tmp_path / "config.yaml"

    def stop(question, shown, secret):
        raise KeyboardInterrupt
    with pytest.raises(KeyboardInterrupt):
        run(path, stop, lambda s: None, check=False)
    assert not path.exists()


class StopAfter(Answers):
    """Answers, then Ctrl+C."""

    def __call__(self, question, shown, secret):
        if not self.answers:
            raise KeyboardInterrupt
        return super().__call__(question, shown, secret)


def test_stopped_init_continues_where_it_stopped(tmp_path):
    path = tmp_path / "mlhs" / "config.yaml"
    with pytest.raises(KeyboardInterrupt):
        run(path, StopAfter(*FIRST[:9]), lambda s: None, transport=TRANSPORT)     # stopped at the models
    draft = tmp_path / "mlhs" / "config.yaml.draft"
    assert not path.exists() and oct(draft.stat().st_mode)[-3:] == "600"
    assert oct(draft.parent.stat().st_mode)[-3:] == "700"
    rest = Answers("", *FIRST[9:])                                                 # "continue?" Enter
    run(path, rest, lambda s: None, transport=TRANSPORT)
    assert rest.asked[0][0].startswith("An earlier `mlhs init` stopped after 9 answer(s)")
    assert rest.asked[1][0] == "  glm-latest: the most tokens of one reply"        # the next one, nothing twice
    cfg = load(path, env={})
    assert cfg.proxy == "http://127.0.0.1:3128" and cfg.key == "sk-good" and cfg.jira_token == "pat"
    assert not draft.exists()


def test_a_stopped_init_can_start_over(tmp_path):
    path = tmp_path / "config.yaml"
    with pytest.raises(KeyboardInterrupt):
        run(path, StopAfter("http://p:1"), lambda s: None, check=False)
    again = Answers("no", *([""] * 12), "", "", "", "")
    run(path, again, lambda s: None, check=False)
    assert again.asked[1][0].startswith("A proxy for what goes outside")
    assert load(path, env={}).proxy == ""


def test_the_ca_file_is_tried(tmp_path):
    import ssl
    import certifi
    pem = open(certifi.where()).read()
    blocks = [b.split("-----END CERTIFICATE-----")[0] for b in pem.split("-----BEGIN CERTIFICATE-----")[1:3]]
    first, second = (f"-----BEGIN CERTIFICATE-----{b}-----END CERTIFICATE-----\n" for b in blocks)
    (tmp_path / "corp.crt").write_text(first)
    (tmp_path / "der.cer").write_bytes(ssl.PEM_cert_to_DER_cert(second))
    (tmp_path / "junk.crt").write_text("not a certificate")
    said = []
    ask = Answers("", str(tmp_path / "junk.crt"), "", str(tmp_path / "corp.crt"), *([""] * 14))
    run(tmp_path / "config.yaml", ask, said.append, check=False)
    assert any("failed:" in s and "junk.crt holds no certificate" in s for s in said)
    assert any("ok: 1 certificate(s) from 1 file(s)" in s for s in said)
    assert load(tmp_path / "config.yaml", env={}).ca_certs == str(tmp_path / "corp.crt")
    from mlhs.network import describe_ca
    (tmp_path / "junk.crt").unlink()
    (tmp_path / "corp.crt").rename(tmp_path / "corp2.crt")
    assert describe_ca(str(tmp_path)) == "2 certificate(s) from 2 file(s)"           # a folder: PEM and DER
