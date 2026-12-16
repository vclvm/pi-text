"""Reading Jira's and Confluence's REST APIs: GET only, only below their REST paths, the token added
here (the model never sees it), redirects followed only within the same site so the token can't
leave it. A token "email:api-token" (Atlassian Cloud) goes as Basic, any other (a personal access
token) as Bearer.
"""

from __future__ import annotations

import base64
import re
from urllib.parse import urljoin, urlsplit

import httpx

REST_PATHS = {"Jira": ("/rest/api/", "/rest/agile/"), "Confluence": ("/rest/api/",)}
MAX_REDIRECTS = 3
TIMEOUT = 30.0


class ServiceError(Exception):
    """A request that failed, in words the model can act on."""


def auth_header(token: str) -> str:
    token = token.strip()
    if not token:
        return ""
    if ":" in token:
        return "Basic " + base64.b64encode(token.encode()).decode()
    return f"Bearer {token}"


class Rest:
    def __init__(self, service: str, base_url: str, token: str, client: httpx.Client):
        u = urlsplit(base_url.strip())
        if u.scheme not in ("http", "https") or not u.hostname:
            raise ValueError(f"{service}: {base_url!r} is not an http(s) URL")
        self.service = service
        self.base = f"{u.scheme}://{u.netloc}{u.path.rstrip('/')}"
        self.origin = f"{u.scheme}://{u.netloc}"
        self.host = u.hostname
        self.auth = auth_header(token)
        self.client = client

    def web(self, path: str) -> str:
        """A link for people: https://corp/jira/browse/ABC-1."""
        return f"{self.base}{path}"

    def get(self, path: str, params: dict | None = None, what: str = "") -> object:
        if not any(path.startswith(p) for p in REST_PATHS[self.service]):
            raise ServiceError(f"{path} is not part of {self.service}'s REST API")
        url = self.base + path
        headers = {"Accept": "application/json", "User-Agent": "mlhs/1.0"}
        if self.auth:
            headers["Authorization"] = self.auth
        for _ in range(MAX_REDIRECTS + 1):
            try:
                r = self.client.get(url, params=params, headers=headers, timeout=TIMEOUT, follow_redirects=False)
            except httpx.HTTPError as e:
                raise ServiceError(self.unreachable(e)) from None
            if r.is_redirect:
                nxt = urljoin(url, r.headers.get("location", ""))
                if not nxt.startswith(self.origin + "/"):
                    raise ServiceError(f"{self.service} redirected to another site ({urlsplit(nxt).netloc}): "
                                       "likely a login page; check the URL and the token")
                url, params = nxt, None
                continue
            if r.status_code != 200:
                raise ServiceError(self.failure(r.status_code, r.text, what or path))
            try:
                return r.json()
            except ValueError:
                raise ServiceError(f"{self.service}'s answer isn't JSON (a login page?): "
                                   f"{_plain(r.text)[:200]}") from None
        raise ServiceError(f"{self.service} redirected more than {MAX_REDIRECTS} times")

    def unreachable(self, e: Exception) -> str:
        text = str(e)
        if re.search(r"name resolution|Name or service not known|nodename nor servname|getaddrinfo", text, re.I):
            why = f"its name {self.host} doesn't resolve (VPN not connected?)"
        elif re.search(r"timed? ?out", text, re.I):
            why = f"{self.host} didn't answer in time"
        elif re.search(r"certificate|SSL", text, re.I):
            why = f"the TLS certificate of {self.host} isn't trusted (network.ca_certs in mlhs's config)"
        else:
            why = f"no connection to {self.host}"
        return (f"{self.service} is unreachable: {why} ({text[:200]}). Other ways (web tools) won't reach it "
                "either, so don't try them: tell the user, who can fix the network and ask again.")

    def failure(self, status: int, body: str, what: str) -> str:
        if status in (502, 503, 504):
            return f"{self.service} answered {status} (down or behind a failing proxy): {_plain(body)[:200]}"
        if status == 401:
            return f"{self.service} didn't accept the token: check {self.service.lower()}.token in mlhs's config"
        if status == 403:
            return f"the token may not read {what}"
        if status == 404:
            return f"{what} doesn't exist, or the token may not see it"
        if status == 400:
            return f"{self.service} refused the query ({what}): {_plain(body)[:300]}"
        return f"HTTP {status}: {_plain(body)[:300]}"


def _plain(text: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", text)).strip()
