"""The web policy of the sandbox (sandbox/addons/egress_policy.py): the boundary between the agent and
the network, so every rule it promises has a test here.

    pip install -r sandbox/requirements-dev.txt
    python -m pytest -q sandbox/test/test_egress_policy.py

No network: names resolve through a stand-in, and nothing is forwarded.
"""
import base64
import importlib.util
import itertools
import os
from pathlib import Path

import pytest
from mitmproxy import http
from mitmproxy.test import tflow

ADDON = Path(__file__).resolve().parents[1] / "addons" / "egress_policy.py"
PRIVATE = {"jira.corp", "wiki.corp", "corp.example", "repo.corp", "intranet.corp"}
_n = itertools.count()


@pytest.fixture
def policy(monkeypatch, tmp_path):
    """load(**env): a fresh copy of the addon, configured by these environment variables."""
    def load(**env):
        for k in [k for k in os.environ if k.startswith(("EGRESS_", "JIRA_", "CONFLUENCE_", "UPSTREAM_"))]:
            monkeypatch.delenv(k)
        monkeypatch.setenv("EGRESS_LOG", str(tmp_path / "egress.log"))
        for k, v in env.items():
            monkeypatch.setenv(k, v)
        spec = importlib.util.spec_from_file_location(f"egress_policy_{next(_n)}", ADDON)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        monkeypatch.setattr(mod, "_private", lambda host: host.lower().rstrip(".") in PRIVATE)
        return mod
    return load


def flow(method="GET", url="http://example.com/", headers=None, content=b""):
    return tflow.tflow(req=http.Request.make(method, url, content, headers or {}))


def run(mod, f):
    mod.requestheaders(f)
    return f


def refused(f):
    return f.response.status_code if f.response else None


# ------------------------------------------------------------------ what the agent may send at all

def test_only_get_and_head_without_a_body(policy):
    mod = policy()
    assert refused(run(mod, flow("GET"))) is None
    assert refused(run(mod, flow("HEAD"))) is None
    for method in ("POST", "PUT", "PATCH", "DELETE", "OPTIONS"):
        assert refused(run(mod, flow(method))) == 405, method
    assert refused(run(mod, flow("GET", content=b"x"))) == 400
    assert refused(run(mod, flow("GET", headers={"Transfer-Encoding": "chunked"}))) == 400
    assert refused(run(mod, flow("GET", headers={"Upgrade": "websocket"}))) == 400


def test_a_refusal_never_leaves_the_proxy(policy):
    f = run(policy(), flow("POST", "http://example.com/x"))
    assert f.metadata["egress"] == "blocked" and b"egress policy" in f.response.content


def test_ports_private_addresses_and_lists(policy):
    mod = policy(EGRESS_DENY="bad.example", EGRESS_ALLOW_PRIVATE="repo.corp")
    assert refused(run(mod, flow(url="http://example.com:8080/"))) == 403
    assert refused(run(mod, flow(url="http://intranet.corp/"))) == 403          # private
    assert refused(run(mod, flow(url="http://repo.corp/x"))) is None            # allowed although private
    assert refused(run(mod, flow(url="http://sub.bad.example/"))) == 403        # denied, subdomains too
    only = policy(EGRESS_ALLOW_ONLY="pypi.org")
    assert refused(run(only, flow(url="http://example.com/"))) == 403
    assert refused(run(only, flow(url="http://files.pypi.org/x"))) is None


def test_tunnels_only_to_the_repositories(policy):
    mod = policy(EGRESS_TUNNEL="repo.corp", EGRESS_ALLOW_PRIVATE="repo.corp")
    other = tflow.tflow(req=http.Request.make("CONNECT", "http://example.com:443/"))
    other.request.host, other.request.port = "example.com", 443
    mod.http_connect(other)
    assert refused(other) == 403
    repo = tflow.tflow(req=http.Request.make("CONNECT", "http://repo.corp:443/"))
    repo.request.host, repo.request.port = "repo.corp", 443
    mod.http_connect(repo)
    assert refused(repo) is None and repo.metadata["egress"] == "tunnel"


def test_approval_unless_listed(policy):
    mod = policy(EGRESS_NO_APPROVAL="registry.npmjs.org")
    assert run(mod, flow(url="http://example.com/")).intercepted
    assert not run(mod, flow(url="http://registry.npmjs.org/x")).intercepted


# ------------------------------------------------------------------ Jira and Confluence

JIRA = dict(JIRA_URL="https://jira.corp", JIRA_TOKEN="pat-jira", EGRESS_ALLOW_PRIVATE="jira.corp,wiki.corp,corp.example",
            EGRESS_NO_APPROVAL="jira.corp,wiki.corp,corp.example")


def test_the_token_goes_to_its_service_only_and_over_https(policy):
    mod = policy(**JIRA, CONFLUENCE_URL="https://wiki.corp/confluence", CONFLUENCE_TOKEN="me@x:tok")
    f = run(mod, flow(url="http://jira.corp/rest/api/2/issue/A-1"))
    assert refused(f) is None
    assert f.request.headers["Authorization"] == "Bearer pat-jira"
    assert (f.request.scheme, f.request.port) == ("https", 443)
    w = run(mod, flow(url="http://wiki.corp/confluence/rest/api/content/1"))
    assert w.request.headers["Authorization"] == "Basic " + base64.b64encode(b"me@x:tok").decode()
    other = run(mod, flow(url="http://example.com/rest/api/2/issue/A-1"))
    assert "Authorization" not in other.request.headers


def test_the_agents_own_authorization_is_dropped(policy):
    anonymous = policy(JIRA_URL="https://jira.corp", EGRESS_ALLOW_PRIVATE="jira.corp")
    f = run(anonymous, flow(url="http://jira.corp/rest/api/2/issue/A-1", headers={"Authorization": "Bearer stolen"}))
    assert "Authorization" not in f.request.headers


def test_one_host_two_services_by_context_path(policy):
    mod = policy(JIRA_URL="https://corp.example/jira", JIRA_TOKEN="j", CONFLUENCE_URL="https://corp.example/wiki",
                 CONFLUENCE_TOKEN="c", EGRESS_ALLOW_PRIVATE="corp.example")
    assert run(mod, flow(url="http://corp.example/jira/rest/api/2/myself")).request.headers["Authorization"] == "Bearer j"
    assert run(mod, flow(url="http://corp.example/wiki/rest/api/content/1?x=/jira")).request.headers["Authorization"] == "Bearer c"


def test_only_the_rest_api_on_their_hosts(policy):
    mod = policy(**JIRA, CONFLUENCE_URL="https://wiki.corp", CONFLUENCE_TOKEN="c")
    for url in ("http://jira.corp/rest/api/2/search?jql=project=A", "http://jira.corp/rest/agile/1.0/board",
                "http://wiki.corp/rest/api/content/search?cql=x"):
        assert refused(run(mod, flow(url=url))) is None, url
    for url in ("http://jira.corp/secure/DeleteIssue.jspa?id=1", "http://jira.corp/browse/A-1",
                "http://jira.corp/logout", "http://wiki.corp/pages/removepage.action?pageId=1",
                "http://wiki.corp/rest/agile/1.0/board"):
        f = run(mod, flow(url=url))
        assert refused(f) == 403 and "Authorization" not in f.request.headers, url
    shared = policy(JIRA_URL="https://corp.example/jira", JIRA_TOKEN="j", CONFLUENCE_URL="https://corp.example/wiki",
                    CONFLUENCE_TOKEN="c", EGRESS_ALLOW_PRIVATE="corp.example")
    assert refused(run(shared, flow(url="http://corp.example/other/rest/api/x"))) == 403
    assert refused(run(shared, flow(url="http://corp.example/jira/rest/api/2/myself"))) is None


def test_writes_to_jira_are_refused_before_the_token_is_added(policy):
    mod = policy(**JIRA)
    for method in ("POST", "PUT", "DELETE"):
        f = run(mod, flow(method, "http://jira.corp/rest/api/2/issue"))
        assert refused(f) == 405 and "Authorization" not in f.request.headers, method


# ------------------------------------------------------------------ writing to Confluence

import asyncio
import json

WIKI = dict(CONFLUENCE_URL="https://wiki.corp/confluence", CONFLUENCE_TOKEN="c", EGRESS_ALLOW_PRIVATE="wiki.corp",
            EGRESS_NO_APPROVAL="wiki.corp", CONFLUENCE_WRITE_PARENTS="100, 200")
CONTENT = "http://wiki.corp/confluence/rest/api/content"
# The tree as Confluence has it: 100 and 200 are the allowed pages; 300 is elsewhere
PAGES = {
    "100": {"id": "100", "type": "page", "title": "Agent notes", "space": {"key": "DEV"}, "ancestors": [{"id": "1"}]},
    "110": {"id": "110", "type": "page", "title": "Report", "space": {"key": "DEV"}, "ancestors": [{"id": "1"}, {"id": "100"}]},
    "111": {"id": "111", "type": "page", "title": "Deep", "space": {"key": "DEV"},
            "ancestors": [{"id": "1"}, {"id": "100"}, {"id": "110"}]},
    "200": {"id": "200", "type": "page", "title": "Drafts", "space": {"key": "OPS"}, "ancestors": []},
    "300": {"id": "300", "type": "page", "title": "Architecture", "space": {"key": "DEV"}, "ancestors": [{"id": "1"}]},
    "301": {"id": "301", "type": "page", "title": "ADR", "space": {"key": "DEV"}, "ancestors": [{"id": "1"}, {"id": "300"}]},
}


def lookup(svc, page_id):
    assert svc["name"] == "confluence"
    return PAGES.get(page_id)


def page(title="New", parent=None, version=None, **extra):
    body = {"type": "page", "title": title, "body": {"storage": {"value": "<p>x</p>", "representation": "storage"}}}
    if parent:
        body["ancestors"] = [{"id": parent}]
    if version:
        body["version"] = {"number": version}
    return json.dumps(body | extra).encode()


def write(mod, method, url, content, headers=None):
    """The flow after both hooks, as mitmproxy runs them (requestheaders, then request with the body)."""
    f = flow(method, url, {"Content-Type": "application/json", **(headers or {})}, content)
    mod.requestheaders(f)
    if not f.response:
        mod._lookup = lookup
        asyncio.run(mod.request(f))
    return f


def test_without_write_parents_confluence_stays_read_only(policy):
    mod = policy(**{k: v for k, v in WIKI.items() if k != "CONFLUENCE_WRITE_PARENTS"})
    f = write(mod, "POST", CONTENT, page(parent="100"))
    assert refused(f) == 405 and "Authorization" not in f.request.headers


def test_a_new_page_below_an_allowed_one_waits_for_approval(policy):
    mod = policy(**WIKI)
    for parent in ("100", "110", "111", "200"):
        f = write(mod, "POST", CONTENT, page(parent=parent, space={"key": "OTHER"}, status="draft"))
        assert refused(f) is None and f.intercepted, parent     # always asked, though wiki.corp needs no approval
        assert f.request.headers["Authorization"] == "Bearer c"
        sent = json.loads(f.request.content)
        assert sent["ancestors"] == [{"id": parent}] and sent["space"]["key"] == PAGES[parent]["space"]["key"]
        assert "status" not in sent                              # only the checked fields go on
        assert "Confluence: create" in f.comment


def test_a_new_page_elsewhere_is_refused(policy):
    mod = policy(**WIKI)
    for content in (page(parent="300"), page(parent="301"), page(parent="1"), page(parent="999"), page(),
                    page(parent="110", type="blogpost"), page(parent="110", ancestors=[{"id": "110"}, {"id": "300"}])):
        f = write(mod, "POST", CONTENT, content)
        assert refused(f) == 403 and not f.intercepted, content


def test_the_body_is_read_strictly(policy):
    mod = policy(**WIKI)
    twice = b'{"type":"page","title":"a","ancestors":[{"id":"110"}],"ancestors":[{"id":"300"}],' \
            b'"body":{"storage":{"value":"x","representation":"storage"}}}'
    assert refused(write(mod, "POST", CONTENT, twice)) == 403
    assert refused(write(mod, "POST", CONTENT, b"not json")) == 403
    assert refused(write(mod, "POST", CONTENT, page(parent="110"), {"Content-Type": "text/plain"})) == 400
    assert refused(write(mod, "POST", CONTENT, page(parent="110"), {"Content-Encoding": "gzip"})) == 400
    big = flow("POST", CONTENT, {"Content-Type": "application/json", "Content-Length": "5000000"})
    mod.requestheaders(big)
    assert refused(big) == 400


def test_changing_a_page_below_an_allowed_one(policy):
    mod = policy(**WIKI)
    f = write(mod, "PUT", CONTENT + "/111", page("Deep v2", version=4))
    assert refused(f) is None and f.intercepted
    sent = json.loads(f.request.content)
    assert sent["id"] == "111" and sent["version"] == {"number": 4} and "ancestors" not in sent
    moved = write(mod, "PUT", CONTENT + "/111", page("Deep", parent="200", version=4))
    assert refused(moved) is None and json.loads(moved.request.content)["ancestors"] == [{"id": "200"}]


def test_the_allowed_pages_themselves_only_their_content(policy):
    mod = policy(**WIKI)
    f = write(mod, "PUT", CONTENT + "/100", page("Agent notes", version=2))
    assert refused(f) is None and f.intercepted
    sent = json.loads(f.request.content)
    assert sent["id"] == "100" and sent["title"] == "Agent notes" and "ancestors" not in sent
    kept = write(mod, "PUT", CONTENT + "/100", page("Agent notes", parent="1", version=2))   # its parent as it is
    assert refused(kept) is None and "ancestors" not in json.loads(kept.request.content)
    for content in (page("Renamed", version=2),                         # another title
                    page("Agent notes", parent="300", version=2),       # moved
                    page("Agent notes")):                               # no version
        assert refused(write(mod, "PUT", CONTENT + "/100", content)) == 403, content
    assert refused(write(mod, "POST", CONTENT, page(parent="1"))) == 403    # nothing next to them
    assert refused(write(mod, "DELETE", CONTENT + "/100", b"")) == 405


def test_others_stay_untouched(policy):
    mod = policy(**WIKI)
    for url, content in ((CONTENT + "/301", page(version=2)),           # elsewhere
                         (CONTENT + "/111", page(parent="300", version=4)),  # moved out
                         (CONTENT + "/110", page(parent="111", version=4)),  # below itself
                         (CONTENT + "/111", page())):                   # no version
        assert refused(write(mod, "PUT", url, content)) == 403, url


def test_every_other_write_to_confluence_is_refused(policy):
    mod = policy(**WIKI)
    for method, url in (("DELETE", CONTENT + "/111"), ("POST", CONTENT + "/111/child/attachment"),
                        ("POST", CONTENT + "/111/copy"), ("PUT", CONTENT + "/111/move/append/200"),
                        ("POST", CONTENT + "?status=draft"), ("PUT", CONTENT + "/111?x=1"),
                        ("POST", "http://wiki.corp/confluence/api/v2/pages"), ("POST", CONTENT + "/blueprint/instance/1")):
        f = write(mod, method, url, page(parent="110"))
        assert refused(f) in (403, 405) and "Authorization" not in f.request.headers, (method, url)
