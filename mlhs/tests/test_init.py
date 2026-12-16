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
    "http://127.0.0.1:3128", "corp, .internal", "",              # network: proxy, no_proxy, certificates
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
    assert cfg.proxy == "http://127.0.0.1:3128" and cfg.no_proxy == ["corp", ".internal"]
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
    # network 3, router 2, models 1 + 2×2 + the default, folders 2: 13; Jira's URL cleared (no token
    # asked then); Confluence's URL and token, the web's two: 4
    answers = [""] * 13 + ["-"] + [""] * 4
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
