"""Reading the public web, safely: GET only, public addresses only, limited in size and time.

Address check: the host is resolved and every address must be public (ipaddress.is_global, not
multicast): no localhost, LAN, link-local, metadata (169.254.169.254), CGNAT, ULA. Without a proxy
the request goes to the checked address itself (the URL carries the IP, the Host header and the TLS
name carry the host), so a DNS answer that changes between the check and the connection (DNS
rebinding) can't steer it inside. Behind a proxy (network.proxy or HTTPS_PROXY) the proxy connects;
the name is still checked here first.

Redirects are followed here, hop by hop, each checked again (the caller decides whether another host
needs the user's approval). The body is read up to MAX_BYTES; HTML becomes text with headings, lists
and code kept, and the page's links listed at the end.
"""

from __future__ import annotations

import ipaddress
import json
import os
import re
import socket
from dataclasses import dataclass, field
from html.parser import HTMLParser
from typing import Callable
from urllib.parse import parse_qs, quote, urljoin, urlsplit, urlunsplit

import httpx

MAX_BYTES = 5_000_000
TIMEOUT = 30.0
MAX_REDIRECTS = 5
MAX_LINKS = 40
TEXT_TYPES = ("text/", "json", "xml", "javascript", "yaml", "csv")

Resolver = Callable[[str, int], list[str]]


class WebError(Exception):
    pass


def resolve(host: str, port: int) -> list[str]:
    try:
        infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except socket.gaierror as e:
        raise WebError(f"{host} doesn't resolve ({e.strerror or e})") from None
    return sorted({i[4][0] for i in infos})


def public(address: str) -> bool:
    ip = ipaddress.ip_address(address.split("%")[0])
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped:
        ip = ip.ipv4_mapped
    return ip.is_global and not ip.is_multicast


def normalize(url: str) -> str:
    """The form URLs are compared in: scheme and host lower case, no fragment, no default port."""
    u = urlsplit(url.strip())
    host = (u.hostname or "").lower()
    port = f":{u.port}" if u.port and u.port not in (80, 443) else ""
    return urlunsplit((u.scheme.lower(), host + port, u.path or "/", u.query, ""))


def host_matches(host: str, patterns) -> bool:
    host = host.lower().rstrip(".")
    for p in patterns or ():
        p = str(p).lower().strip().lstrip("*").lstrip(".")
        if p and (host == p or host.endswith("." + p)):
            return True
    return False


@dataclass
class Reply:
    url: str                 # the final URL, after redirects
    status: int
    type: str
    body: bytes
    truncated: bool = False


@dataclass
class Fetcher:
    client: httpx.Client
    deny: list = field(default_factory=list)        # hosts never fetched (with subdomains)
    allow_private: list = field(default_factory=list)   # hosts whose address may be private (the SearXNG)
    proxied: bool = False
    resolver: Resolver = resolve

    def check(self, url: str) -> tuple[str, str | None]:
        """(host, the address to connect to, or None behind a proxy). Raises WebError."""
        u = urlsplit(url)
        if u.scheme not in ("http", "https") or not u.hostname:
            raise WebError(f"only http(s) URLs with a host: {url}")
        if u.username or u.password:
            raise WebError("URLs with a user name or password are refused")
        host = u.hostname.lower().rstrip(".")
        if host_matches(host, self.deny):
            raise WebError(f"{host} is on the deny list")
        port = u.port or (443 if u.scheme == "https" else 80)
        addresses = self.resolver(host, port)
        if not addresses:
            raise WebError(f"{host} doesn't resolve")
        if not host_matches(host, self.allow_private):
            private = [a for a in addresses if not public(a)]
            if private:
                raise WebError(f"{host} resolves to a non-public address ({private[0]}): refused, the web tools "
                               "read only the public web")
        return host, None if self.proxied else addresses[0]

    def _once(self, url: str) -> httpx.Response:
        host, address = self.check(url)
        u = urlsplit(url)
        target, extensions, headers = url, {}, {"User-Agent": "mlhs/1.0", "Accept": "*/*"}
        if address is not None:                   # pinned: connect to the address that was checked
            ip = f"[{address}]" if ":" in address else address
            target = urlunsplit((u.scheme, ip + (f":{u.port}" if u.port else ""), u.path or "/", u.query, ""))
            headers["Host"] = u.netloc.split("@")[-1]
            if u.scheme == "https":
                extensions["sni_hostname"] = host
        request = self.client.build_request("GET", target, headers=headers, extensions=extensions,
                                            timeout=TIMEOUT)
        try:
            return self.client.send(request, stream=True, follow_redirects=False)
        except httpx.HTTPError as e:
            raise WebError(f"{host}: {e}") from None

    def get(self, url: str, approve_hop: Callable[[str, str], None]) -> Reply:
        """approve_hop(from, to) for a redirect to another host: raises WebError to refuse."""
        for _ in range(MAX_REDIRECTS + 1):
            r = self._once(url)
            try:
                if r.is_redirect and r.headers.get("location"):
                    nxt = urljoin(url, r.headers["location"])
                    if urlsplit(nxt).hostname != urlsplit(url).hostname:
                        approve_hop(url, nxt)
                    url = nxt
                    continue
                body, truncated = bytearray(), False
                for chunk in r.iter_bytes():
                    body += chunk
                    if len(body) > MAX_BYTES:
                        truncated = True
                        break
                return Reply(url, r.status_code, r.headers.get("content-type", ""), bytes(body[:MAX_BYTES]), truncated)
            finally:
                r.close()
        raise WebError(f"more than {MAX_REDIRECTS} redirects")


# ---------------------------------------------------------------------------- HTML as text

class _Text(HTMLParser):
    SKIP = {"script", "style", "noscript", "svg", "template", "iframe", "head"}
    BLOCK = {"p", "div", "section", "article", "header", "footer", "main", "aside", "nav", "table", "tr", "ul",
             "ol", "dl", "dt", "dd", "blockquote", "figure", "figcaption", "form", "br", "hr"}

    def __init__(self, base: str):
        super().__init__(convert_charrefs=True)
        self.base, self.out, self.skip, self.pre = base, [], 0, 0
        self.links: list[tuple[str, str]] = []
        self._href: str | None = None
        self._anchor: list[str] = []

    def handle_starttag(self, tag, attrs):
        if tag in self.SKIP:
            self.skip += 1
        elif tag in ("h1", "h2", "h3", "h4", "h5", "h6"):
            self.out.append("\n\n" + "#" * int(tag[1]) + " ")
        elif tag == "li":
            self.out.append("\n- ")
        elif tag == "pre":
            self.pre += 1
            self.out.append("\n```\n")
        elif tag in ("td", "th"):
            self.out.append(" | ")
        elif tag in self.BLOCK:
            self.out.append("\n")
        elif tag == "a":
            href = dict(attrs).get("href") or ""
            self._href = urljoin(self.base, href) if href and not href.startswith(("#", "javascript:", "mailto:")) else None
            self._anchor = []

    def handle_endtag(self, tag):
        if tag in self.SKIP:
            self.skip = max(0, self.skip - 1)
        elif tag in ("h1", "h2", "h3", "h4", "h5", "h6"):
            self.out.append("\n\n")
        elif tag == "pre":
            self.pre = max(0, self.pre - 1)
            self.out.append("\n```\n")
        elif tag in self.BLOCK:
            self.out.append("\n")
        elif tag == "a" and self._href:
            text = " ".join("".join(self._anchor).split())
            if self._href.startswith(("http://", "https://")) and len(self.links) < 500:
                self.links.append((text, self._href))
            self._href = None

    def handle_data(self, data):
        if self.skip:
            return
        if self._href is not None:
            self._anchor.append(data)
        self.out.append(data if self.pre else re.sub(r"\s+", " ", data))


def html_to_text(html: str, base: str) -> tuple[str, list[tuple[str, str]]]:
    p = _Text(base)
    try:
        p.feed(html)
        p.close()
    except Exception:
        pass
    text = "".join(p.out)
    text = re.sub(r"[ \t]+\n", "\n", text)
    text = re.sub(r"\n[ \t]+", "\n", text)
    text = re.sub(r"\n{3,}", "\n\n", text).strip()
    seen, links = set(), []
    for t, href in p.links:
        key = normalize(href)
        if key not in seen:
            seen.add(key)
            links.append((t, href))
    return text, links


def decode(body: bytes, content_type: str) -> str:
    m = re.search(r"charset=([\w-]+)", content_type, re.I)
    for enc in ((m.group(1),) if m else ()) + ("utf-8", "latin-1"):
        try:
            return body.decode(enc)
        except (LookupError, UnicodeDecodeError):
            continue
    return body.decode("utf-8", errors="replace")


def is_text(content_type: str) -> bool:
    t = content_type.lower()
    return not t or any(x in t for x in TEXT_TYPES)


# ---------------------------------------------------------------------------- search

@dataclass
class Result:
    title: str
    url: str
    snippet: str


def ddg_url(query: str) -> str:
    return "https://html.duckduckgo.com/html/?q=" + quote(query)


def parse_ddg(html: str) -> list[Result]:
    out = []
    pattern = re.compile(r'class="result__a"[^>]*href="([^"]+)"[^>]*>(.*?)</a>.*?class="result__snippet"[^>]*>(.*?)</a>', re.S)
    for m in pattern.finditer(html):
        href = m.group(1).replace("&amp;", "&")
        if href.startswith("//"):
            href = "https:" + href
        uddg = parse_qs(urlsplit(href).query).get("uddg")
        if uddg:
            href = uddg[0]
        strip = lambda s: " ".join(html_to_text(s, "")[0].split())
        out.append(Result(strip(m.group(2)), href, strip(m.group(3))))
        if len(out) >= 10:
            break
    return out


def searxng_url(base: str, query: str) -> str:
    return base.rstrip("/") + "/search?format=json&q=" + quote(query)


def parse_searxng(body: str) -> list[Result]:
    try:
        data = json.loads(body)
    except ValueError:
        raise WebError("the SearXNG answer isn't JSON (is format=json enabled in its settings?)") from None
    return [Result(str(i.get("title") or ""), str(i.get("url") or ""), str(i.get("content") or ""))
            for i in (data.get("results") or [])[:10] if i.get("url")]


def proxied(cfg_proxy: str) -> bool:
    return bool(cfg_proxy) or any(os.environ.get(k) for k in ("HTTPS_PROXY", "https_proxy", "HTTP_PROXY",
                                                                "http_proxy", "ALL_PROXY", "all_proxy"))
