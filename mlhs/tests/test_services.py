"""Jira and Confluence through the GET-only client, against a fake server."""

import base64
import json

import httpx
import pytest

from mlhs.access import Areas
from mlhs.services import confluence as cf
from mlhs.services.jira import Jira, keys_in
from mlhs.services.rest import Rest, ServiceError, auth_header
from mlhs.tools import Context, Registry
from mlhs.tools.atlassian import confluence_tools, jira_tools


def issue(key, summary, kind="Story", status="Open", **fields):
    return {"key": key, "fields": {"summary": summary, "issuetype": {"name": kind}, "status": {"name": status},
                                   "description": f"Text of {key}.", **fields}}


ISSUES = {
    "ABC-1": issue("ABC-1", "Checkout epic", "Epic"),
    "ABC-123": issue("ABC-123", "Longer retry", customfield_10008="ABC-1",
                     subtasks=[{"key": "ABC-124", "fields": {"summary": "Tests"}}],
                     issuelinks=[{"type": {"inward": "is blocked by", "outward": "blocks"},
                                  "inwardIssue": {"key": "XYZ-9", "fields": {"summary": "NPE"}}}],
                     comment={"comments": [{"author": {"displayName": "Bob"}, "created": "2026-12-01", "body": "LGTM"}]}),
    "ABC-124": issue("ABC-124", "Tests", "Sub-task", parent={"key": "ABC-123", "fields": {"summary": "Longer retry"}}),
    "XYZ-9": issue("XYZ-9", "NPE in retry", "Bug"),
    "ABC-200": issue("ABC-200", "Other story in the epic", customfield_10008="ABC-1"),
}


class Server:
    def __init__(self):
        self.requests = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        path, q = request.url.path, request.url.params
        if path == "/jira/rest/api/2/field":
            return httpx.Response(200, json=[{"id": "customfield_10008", "name": "Epic Link"}])
        if path == "/jira/rest/api/2/project":
            return httpx.Response(200, json=[{"key": "ABC"}, {"key": "XYZ"}])
        if path.startswith("/jira/rest/api/2/issue/") and path.endswith("/remotelink"):
            if "ABC-123" in path:
                return httpx.Response(200, json=[{"object": {"title": "Retry design",
                                                             "url": "https://wiki.corp/pages/viewpage.action?pageId=42"}}])
            return httpx.Response(200, json=[])
        if path.startswith("/jira/rest/api/2/issue/"):
            key = path.rsplit("/", 1)[1]
            if key == "ABC-401":
                return httpx.Response(401, text="no")
            return httpx.Response(200, json=ISSUES[key]) if key in ISSUES else httpx.Response(404, text="none")
        if path == "/jira/rest/api/2/search":
            if '"Epic Link" = ABC-1' in q["jql"]:
                return httpx.Response(200, json={"issues": [ISSUES["ABC-123"], ISSUES["ABC-200"]]})
            return httpx.Response(200, json={"issues": [ISSUES["XYZ-9"]]})
        if path == "/jira/rest/api/2/redirect":
            return httpx.Response(302, headers={"location": "https://login.evil.example/sso"})
        if path == "/wiki/rest/api/content/search":
            return httpx.Response(200, json={"results": [{"id": "42", "title": "Retry design", "space": {"key": "DEV"},
                                                          "_links": {"webui": "/display/DEV/Retry"}}], "totalSize": 1})
        if path in ("/wiki/rest/api/content/42", "/wiki/rest/api/content"):
            page = {"id": "42", "title": "Retry design", "space": {"key": "DEV", "name": "Dev"},
                    "body": {"storage": {"value": "<h2>Why</h2><p>Backoff <strong>200 ms</strong>.</p>"}}}
            return httpx.Response(200, json=page if path.endswith("42") else {"results": [page]})
        return httpx.Response(404, text="?")


@pytest.fixture
def server():
    return Server()


@pytest.fixture
def ctx(tmp_path):
    (tmp_path / "p").mkdir()
    return Context(Areas.create(tmp_path / "p", tmp_path / "notes"))


def clients(server, jira_token="pat-1", wiki_token="me@corp:api"):
    http = httpx.Client(transport=httpx.MockTransport(server))
    return (Jira(Rest("Jira", "https://jira.corp/jira/", jira_token, http)),
            Rest("Confluence", "https://wiki.corp/wiki", wiki_token, http))


def test_tokens_basic_or_bearer():
    assert auth_header("pat-1") == "Bearer pat-1"
    assert auth_header("me@corp:api") == "Basic " + base64.b64encode(b"me@corp:api").decode()
    assert auth_header("") == ""


def test_jira_issue_with_linked(server, ctx):
    jira, _ = clients(server)
    tools = Registry(jira_tools(jira))
    out = tools.call("jira_issue", {"key": "abc-123", "linked": True}, ctx)
    assert "# ABC-123: Longer retry" in out and "is blocked by XYZ-9: NPE" in out and "Bob, 2026-12-01: LGTM" in out
    assert "URL: https://jira.corp/jira/browse/ABC-123" in out and "# XYZ-9: NPE in retry" in out
    assert all(r.method == "GET" and r.headers["Authorization"] == "Bearer pat-1" for r in server.requests)
    assert tools.call("jira_issue", {"key": "ABC-999"}, ctx) == "Error: ABC-999 doesn't exist, or the token may not see it"
    assert "didn't accept the token" in tools.call("jira_issue", {"key": "ABC-401"}, ctx)
    assert tools.call("jira_issue", {"key": "not a key"}, ctx).startswith("Error:")


def test_jira_tree_from_a_subtask_reaches_the_epic_and_its_stories(server, ctx):
    jira, _ = clients(server)
    out = Registry(jira_tools(jira)).call("jira_related", {"key": "ABC-124"}, ctx)
    hierarchy = out.split("Hierarchy:\n")[1].split("\n\n")[0].splitlines()
    tree = [l for l in hierarchy if l.lstrip().startswith("- ")]
    assert tree[0].startswith("- ABC-1 [Epic, Open] Checkout epic")                  # the top
    assert tree[1].startswith("  - ABC-123 [Story, Open] Longer retry")
    assert tree[2].startswith("    - ABC-124 [Sub-task, Open] Tests  ◀ the issue asked for")
    assert any(l.startswith("  - ABC-200 [Story, Open] Other story") for l in tree)  # a sibling, one line
    assert "Text of ABC-200" not in out and "Text of ABC-1." in out                 # only the chain described
    assert "- XYZ-9 [Bug, Open] NPE in retry  ← is blocked by ABC-123" not in out
    assert "XYZ-9 [Bug, Open] NPE in retry  ← blocks ABC-123" in out                 # XYZ-9 blocks ABC-123
    assert "Retry design https://wiki.corp/pages/viewpage.action?pageId=42" in out


def test_jira_tree_from_an_epic_goes_all_the_way_down(server, ctx):
    jira, _ = clients(server)
    out = Registry(jira_tools(jira)).call("jira_related", {"key": "ABC-1", "depth": 0}, ctx)
    assert "- ABC-1 [Epic, Open] Checkout epic  ◀ the issue asked for" in out
    assert "  - ABC-123 [Story" in out and "    - ABC-124 [Sub-task" in out and "  - ABC-200 [Story" in out
    assert "Linked issues" not in out                                                 # depth 0: no links
    small = Registry(jira_tools(jira)).call("jira_related", {"key": "ABC-1", "limit": 3, "depth": 2}, ctx)
    assert "more not read (limit 3)" in small


def test_jira_search_and_project_keys(server, ctx):
    jira, _ = clients(server)
    assert "XYZ-9" in Registry(jira_tools(jira)).call("jira_search", {"jql": "text ~ npe"}, ctx)
    assert keys_in("feature/abc-123-x and release-2024, utf-8, ZZZ-1", jira.projects(), any_case=True) == ["ABC-123"]


def test_keys_without_the_project_list():
    assert keys_in("feature/abc-123-retry", any_case=True) == ["ABC-123"]
    assert keys_in("release-2024 utf-8 hotfix-3 v1-2", any_case=True) == []
    assert keys_in("ABC-123: fix, see DEF-7; abc-9") == ["ABC-123", "DEF-7"]


def test_redirects_off_site_and_non_rest_paths_are_refused(server):
    jira, _ = clients(server)
    with pytest.raises(ServiceError, match="another site"):
        jira.rest.get("/rest/api/2/redirect")
    with pytest.raises(ServiceError, match="not part of"):
        jira.rest.get("/secure/admin")
    assert not any(r.url.host == "login.evil.example" for r in server.requests)


def test_unreachable_is_said_plainly(ctx):
    def down(request):
        raise httpx.ConnectError("[Errno 8] nodename nor servname provided, or not known")
    rest = Rest("Jira", "https://jira.corp", "t", httpx.Client(transport=httpx.MockTransport(down)))
    out = Registry(jira_tools(Jira(rest))).call("jira_issue", {"key": "ABC-1"}, ctx)
    assert "Jira is unreachable: its name jira.corp doesn't resolve" in out and "don't try them" in out


def test_confluence_search_and_page(server, ctx):
    _, wiki = clients(server)
    tools = Registry(confluence_tools(wiki))
    found = tools.call("confluence_search", {"query": "retry", "space": "DEV"}, ctx)
    assert "Retry design | id 42 | space DEV | https://wiki.corp/wiki/display/DEV/Retry" in found
    cql = json.dumps(server.requests[-1].url.params["cql"])
    assert 'space = \\"DEV\\"' in cql
    page = tools.call("confluence_page", {"page": "https://wiki.corp/pages/viewpage.action?pageId=42"}, ctx)
    assert "## Why" in page and "Backoff **200 ms**." in page
    assert "## Why" in tools.call("confluence_page", {"page": "DEV:Retry design"}, ctx)
    assert server.requests[-1].headers["Authorization"].startswith("Basic ")
    assert tools.call("confluence_page", {"page": "https://wiki.corp/x/AbCd"}, ctx).startswith("Error:")


def test_storage_format_as_text():
    xml = ('<h2>Setup</h2><p>Run <code>make</code> &amp; <strong>wait</strong>.</p>'
           '<ul><li>one</li><li>two</li></ul>'
           '<ac:structured-macro ac:name="code"><ac:parameter ac:name="language">bash</ac:parameter>'
           '<ac:plain-text-body><![CDATA[echo "<a>" && ls]]></ac:plain-text-body></ac:structured-macro>'
           '<table><tbody><tr><th>Key</th><th>Value</th></tr><tr><td>a</td><td>1</td></tr></tbody></table>'
           '<p><ac:link><ri:page ri:content-title="Other Page" /></ac:link> and <a href="https://x.example">site</a></p>'
           '<ac:structured-macro ac:name="toc"><ac:parameter ac:name="maxLevel">2</ac:parameter></ac:structured-macro>')
    text = cf.storage_to_text(xml)
    assert text.startswith("## Setup\n\nRun `make` & **wait**.")
    assert "\n- one\n- two" in text
    assert '```bash\necho "<a>" && ls\n```' in text
    assert "| Key | Value |\n| a | 1 |" in text
    assert "[Other Page] and [site](https://x.example)" in text
    assert "maxLevel" not in text


def test_page_refs():
    assert cf.page_ref("123456") == {"id": "123456"}
    assert cf.page_ref("https://you.atlassian.net/wiki/spaces/DEV/pages/987/Some+Title") == {"id": "987"}
    assert cf.page_ref("https://wiki.corp/display/DEV/%D0%9F%D0%BB%D0%B0%D0%BD") == {"space": "DEV", "title": "План"}
    assert cf.page_ref("DEV: Release Process") == {"space": "DEV", "title": "Release Process"}
    assert cf.page_ref("just words") is None
