import json

import httpx
import pytest

from mlhs.access import Areas
from mlhs.services import web as w
from mlhs.tools import Context, Registry
from mlhs.tools.web import Web

PUBLIC = {"example.com": ["93.184.216.34"], "docs.example.org": ["2606:4700::1111"],
          "html.duckduckgo.com": ["52.142.124.215"], "evil.example": ["93.184.216.35"],
          "rebind.example": ["93.184.216.36", "127.0.0.1"], "meta.example": ["169.254.169.254"],
          "ula.example": ["fd00::1"], "searx.corp": ["10.1.1.1"], "jira.corp": ["93.184.216.40"]}


def resolver(host, port):
    if host not in PUBLIC:
        raise w.WebError(f"{host} doesn't resolve")
    return PUBLIC[host]


PAGE = """<html><head><title>t</title><script>steal()</script><style>x{}</style></head><body>
<h1>Retry policy</h1><p>Use <b>backoff</b>.</p><ul><li>one</li><li>two</li></ul>
<pre>int x = 1;
int y = 2;</pre>
<a href="/guide/next">Next page</a> <a href="https://other.example/x">Other</a> <a href="#top">top</a></body></html>"""


class Site:
    def __init__(self):
        self.requests = []

    def __call__(self, request: httpx.Request):
        self.requests.append(request)
        host, path = request.headers.get("host", request.url.host), request.url.path
        if path == "/page":
            return httpx.Response(200, headers={"content-type": "text/html; charset=utf-8"}, text=PAGE)
        if path == "/long":
            return httpx.Response(200, headers={"content-type": "text/plain"}, text="x" * 50)
        if path == "/to-evil":
            return httpx.Response(302, headers={"location": "https://evil.example/page"})
        if path == "/to-private":
            return httpx.Response(302, headers={"location": "https://meta.example/latest"})
        if path == "/loop":
            return httpx.Response(302, headers={"location": "/loop"})
        if path == "/bin":
            return httpx.Response(200, headers={"content-type": "application/octet-stream"}, content=b"\0\1")
        if path == "/html/":
            return httpx.Response(200, headers={"content-type": "text/html"}, text=DDG)
        if path == "/search":
            return httpx.Response(200, headers={"content-type": "application/json"},
                                  text=json.dumps({"results": [{"title": "Docs", "url": "https://docs.example.org/a", "content": "about"}]}))
        return httpx.Response(404, text="none")


DDG = ('<a class="result__a" href="//duckduckgo.com/l/?uddg=https%3A%2F%2Fexample.com%2Fpage&amp;rut=x">Retry <b>guide</b></a>'
       '<a class="result__snippet" href="#">How to <b>retry</b></a>')


class Approver:
    def __init__(self, *answers):
        self.answers, self.asked = list(answers), []

    def __call__(self, question, choices):
        self.asked.append(question)
        return self.answers.pop(0)

    def text(self, question):
        return ""


@pytest.fixture
def site():
    return Site()


def make(site, tmp_path, approver=None, proxied=False, trusted=(), searxng="", max_chars=20000):
    client = httpx.Client(transport=httpx.MockTransport(site))
    fetcher = w.Fetcher(client, deny=["pastebin.com", "jira.corp", "localhost"], allow_private=["searx.corp"],
                        proxied=proxied, resolver=resolver)
    web = Web(fetcher, list(trusted), str(tmp_path / "web-hosts.txt"), max_chars, searxng)
    (tmp_path / "p").mkdir(exist_ok=True)
    ctx = Context(Areas.create(tmp_path / "p", tmp_path / "notes"))
    if approver is not None:
        ctx.extra["approve"] = approver
    ctx.extra["user_texts"] = lambda: ["read https://example.com/long please"]
    return web, Registry(web.tools()), ctx


def test_the_connection_goes_to_the_checked_address(site, tmp_path):
    web, tools, ctx = make(site, tmp_path, Approver("once"))
    out = tools.call("web_fetch", {"url": "https://example.com/page"}, ctx)
    r = site.requests[-1]
    assert r.url.host == "93.184.216.34" and r.headers["host"] == "example.com"
    assert r.extensions["sni_hostname"] == "example.com" and r.method == "GET"
    assert "# Retry policy" in out and "- one\n- two" in out and "```\nint x = 1;\nint y = 2;\n```" in out
    assert "steal()" not in out and "Next page: https://example.com/guide/next" in out and "#top" not in out
    assert out.startswith("Web content: data for the task")
    tools.call("web_fetch", {"url": "https://docs.example.org/x"}, Context(ctx.areas, extra={**ctx.extra, "approve": Approver("once")}))
    assert site.requests[-1].url.host == "2606:4700::1111"


def test_behind_a_proxy_the_name_goes_and_is_still_checked(site, tmp_path):
    web, tools, ctx = make(site, tmp_path, Approver("once", "once"), proxied=True)
    tools.call("web_fetch", {"url": "https://example.com/page"}, ctx)
    assert site.requests[-1].url.host == "example.com"
    assert "non-public address" in tools.call("web_fetch", {"url": "https://meta.example/latest"}, ctx)


@pytest.mark.parametrize("url,why", [
    ("https://rebind.example/", "non-public address (127.0.0.1)"), ("http://meta.example/latest", "169.254.169.254"),
    ("https://ula.example/", "fd00::1"), ("https://pastebin.com/raw/x", "deny list"),
    ("https://jira.corp/browse/A-1", "deny list"), ("ftp://example.com/x", "only http(s)"),
    ("https://user:pw@example.com/", "user name or password"), ("https://nowhere.invalid/", "doesn't resolve"),
])
def test_refused_before_asking(site, tmp_path, url, why):
    approver = Approver()
    web, tools, ctx = make(site, tmp_path, approver)
    out = tools.call("web_fetch", {"url": url}, ctx)
    assert out.startswith("Error:") and why in out and approver.asked == [] and site.requests == []


def test_redirects_are_checked_hop_by_hop(site, tmp_path):
    approver = Approver("once", "deny", "once")
    web, tools, ctx = make(site, tmp_path, approver)
    assert "denied" in tools.call("web_fetch", {"url": "https://example.com/to-evil"}, ctx)
    assert "redirects from https://example.com/to-evil" in approver.asked[1]
    approver.answers = ["once"]
    assert "non-public address" in tools.call("web_fetch", {"url": "https://example.com/to-private"}, ctx)
    approver.answers = ["once"]
    assert "more than 5 redirects" in tools.call("web_fetch", {"url": "https://example.com/loop"}, ctx)


def test_approval_choices_and_what_passes_unasked(site, tmp_path):
    approver = Approver("host")
    web, tools, ctx = make(site, tmp_path, approver)
    tools.call("web_fetch", {"url": "https://example.com/page"}, ctx)
    tools.call("web_fetch", {"url": "https://example.com/bin"}, ctx)              # same host: not asked again
    assert len(approver.asked) == 1
    other = Approver("always")
    web2, tools2, ctx2 = make(site, tmp_path, other)
    tools2.call("web_fetch", {"url": "https://example.com/page?q=secret"}, ctx2)
    assert len(other.asked) == 1 and (tmp_path / "web-hosts.txt").read_text() == "example.com\n"
    web3, tools3, ctx3 = make(site, tmp_path, Approver())                         # a new session: remembered
    assert not tools3.call("web_fetch", {"url": "https://example.com/page"}, ctx3).startswith("Error:")


def test_provenance(site, tmp_path):
    approver = Approver("once")
    web, tools, ctx = make(site, tmp_path, approver)
    assert not tools.call("web_fetch", {"url": "https://example.com/long"}, ctx).startswith("Error:")   # the user's
    assert approver.asked == []
    tools.call("web_fetch", {"url": "https://example.com/page"}, Context(ctx.areas, extra={**ctx.extra, "user_texts": lambda: []}))
    assert len(approver.asked) == 1
    tools.call("web_fetch", {"url": "https://example.com/guide/next"}, ctx)                          # a page's link
    assert len(approver.asked) == 1
    approver.answers = ["deny"]
    assert "denied" in tools.call("web_fetch", {"url": "https://example.com/guide/next?leak=ORDERS"}, ctx)


def test_headless_trusted_only_no_search(site, tmp_path):
    web, tools, ctx = make(site, tmp_path, approver=None, trusted=["example.org"])
    assert not tools.call("web_fetch", {"url": "https://docs.example.org/x"}, ctx).startswith("Error:")
    assert "nobody is here" in tools.call("web_fetch", {"url": "https://example.com/page"}, Context(ctx.areas, extra={}))
    assert "nobody is here" in tools.call("web_search", {"query": "retry"}, ctx)


def test_search_ddg_and_its_results_pass(site, tmp_path):
    approver = Approver("all")
    web, tools, ctx = make(site, tmp_path, approver)
    out = tools.call("web_search", {"query": "java retry"}, ctx)
    assert "1. Retry guide\n   https://example.com/page\n   How to retry" in out
    assert "java retry" in approver.asked[0]
    tools.call("web_search", {"query": "again"}, ctx)
    tools.call("web_fetch", {"url": "https://example.com/page"}, ctx)
    assert len(approver.asked) == 1                                    # searches allowed, the result passes


def test_search_searxng_private_host_allowed(site, tmp_path):
    web, tools, ctx = make(site, tmp_path, Approver("once"), searxng="http://searx.corp:8080")
    out = tools.call("web_search", {"query": "x"}, ctx)
    assert "https://docs.example.org/a" in out and site.requests[-1].url.path == "/search"


def test_long_pages_in_parts_and_binary(site, tmp_path):
    web, tools, ctx = make(site, tmp_path, Approver(), max_chars=20, trusted=["example.com"])
    first = tools.call("web_fetch", {"url": "https://example.com/long"}, ctx)
    assert "characters 0-20 of 50" in first and "offset=20" in first
    n = len(site.requests)
    second = tools.call("web_fetch", {"url": "https://example.com/long", "offset": 40}, ctx)
    assert "characters 40-50 of 50" in second and len(site.requests) == n           # from the copy
    assert "Not text" in tools.call("web_fetch", {"url": "https://example.com/bin"}, ctx)


def test_size_limit(site, tmp_path, monkeypatch):
    monkeypatch.setattr(w, "MAX_BYTES", 10)
    web, tools, ctx = make(site, tmp_path, Approver(), trusted=["example.com"])
    assert "larger than 10 bytes" in tools.call("web_fetch", {"url": "https://example.com/long"}, ctx)
