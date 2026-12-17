"""Egress policy for the agent sandbox (mitmproxy addon).

Clients send plain HTTP proxy requests ("GET http://host/path"), so the method is visible without
decrypting anything. Allowed: GET/HEAD to public hosts on the allowed ports, without a request body
or protocol upgrade. Encrypted tunnels (CONNECT) are refused, the proxy couldn't see what goes
through them, except to the hosts in EGRESS_TUNNEL: your artifact repositories, which answer HTTPS
only. Those tunnels pass through untouched (no decryption, the client sees the real certificate). Everything refused is answered by the proxy itself and never leaves it. Allowed
requests are paused for approval in the mitmproxy console, except for hosts in EGRESS_NO_APPROVAL,
then forwarded: to the upstream proxy when mitmproxy runs with --mode upstream:URL, or directly for
hosts in UPSTREAM_NO_PROXY (an internal artifact repository, for example).

Environment (all optional; lists are comma-separated domains, subdomains included):
  EGRESS_ALLOW_ONLY     only these domains
  EGRESS_DENY           always blocked
  EGRESS_ALLOW_PRIVATE  allowed although they resolve to private addresses (an internal package mirror)
  EGRESS_NO_APPROVAL    allowed without pausing (package registries)
  EGRESS_PORTS          allowed ports, default 80,443
  EGRESS_TUNNEL         encrypted tunnels (CONNECT) allowed to these, without approval
  UPSTREAM_PROXY        the upstream proxy of --mode upstream (needed to know where the rest goes)
  UPSTREAM_NO_PROXY     domains reached directly, not through the upstream proxy
  EGRESS_LOG            journal of every decision, default ~/.mitmproxy/egress.log
  EGRESS_WEB_TOKENS     folder of the tokens of `pibox run --allow-search` runs (requests without approval)
A plain request with "X-Pibox-Https: 1" (the agent's web tools, for an https:// page) leaves as HTTPS.
  JIRA_URL, JIRA_TOKEN  requests to Jira's host get "Authorization" here, so the token never enters
                        the agent's container. With an https:// JIRA_URL they leave as HTTPS, also
                        when the agent asked for http://: the token never travels in plain text.
                        A token "email:api-token" (Jira Cloud) goes as Basic, any other as Bearer
                        (a personal access token of Jira Server / Data Center).
  CONFLUENCE_URL, CONFLUENCE_TOKEN  the same for Confluence. When both live on one host (/jira and
                        /wiki), the longer matching context path decides whose token a request gets.
                        Only GET/HEAD pass here, so neither can be changed with these tokens, and
                        on their hosts only their REST API (<context path>/rest/api/…, Jira's
                        /rest/agile/… too): old web actions (/secure/…Action.jspa) can't be reached.
  CONFLUENCE_WRITE_PARENTS  ids of Confluence pages under which the agent may create and change pages,
                        and whose own content it may change (see "Writing to Confluence" below).
                        Empty: Confluence stays read-only.
"""
import asyncio
import base64
import json
import ssl
import urllib.error
import urllib.request
import ipaddress
import logging
import os
import re
import socket
import time

from mitmproxy import ctx, http, tcp, udp
from mitmproxy.net import server_spec
from urllib.parse import urlsplit


def _domains(name: str) -> set:
    return {d.strip().lower().lstrip(".") for d in os.environ.get(name, "").split(",") if d.strip()}


ALLOWED_METHODS = {"GET", "HEAD"}
ALLOWED_PORTS = {int(p) for p in os.environ.get("EGRESS_PORTS", "80,443").split(",") if p.strip()}
ALLOW_ONLY = _domains("EGRESS_ALLOW_ONLY")
DENY = _domains("EGRESS_DENY")
ALLOW_PRIVATE = _domains("EGRESS_ALLOW_PRIVATE")
NO_APPROVAL = _domains("EGRESS_NO_APPROVAL")
TUNNEL = _domains("EGRESS_TUNNEL")
NO_PROXY = _domains("UPSTREAM_NO_PROXY")
UPSTREAM = server_spec.parse(os.environ["UPSTREAM_PROXY"], "http") if os.environ.get("UPSTREAM_PROXY") else None
# With UPSTREAM_PROXY: a second mitmproxy listener in regular mode on EGRESS_DIRECT_PORT (compose.yaml
# starts it), through which tunnels to UPSTREAM_NO_PROXY hosts connect directly. It is reached at
# 127.0.0.2: mitmproxy refuses connections to its own listeners at 127.0.0.1/localhost (loop guard).
# Only connections from the loopback count as internal (not checked again); anyone else connecting
# to that port goes through the same policy as on the main port.
DIRECT = ("http", ("127.0.0.2", int(os.environ["EGRESS_DIRECT_PORT"]))) if os.environ.get("EGRESS_DIRECT_PORT") else None


def _service(name: str, url: str, token: str) -> dict | None:
    """A service the proxy logs in to: its host, context path, whether it speaks TLS, its port, and
    the Authorization header ("" = none). None without a usable URL."""
    u = urlsplit(url.strip())
    if u.scheme not in ("http", "https") or not u.hostname:
        return None
    token = token.strip()
    if ":" in token:
        auth = "Basic " + base64.b64encode(token.encode()).decode()
    else:
        auth = f"Bearer {token}" if token else ""
    return {"name": name, "host": u.hostname.lower(), "path": u.path.rstrip("/"), "tls": u.scheme == "https",
            "port": u.port or (443 if u.scheme == "https" else 80), "auth": auth}


REST_PATHS = {"jira": ("/rest/api/", "/rest/agile/"), "confluence": ("/rest/api/",)}

SERVICES = [s for s in (_service("jira", os.environ.get("JIRA_URL", ""), os.environ.get("JIRA_TOKEN", "")),
                        _service("confluence", os.environ.get("CONFLUENCE_URL", ""), os.environ.get("CONFLUENCE_TOKEN", "")))
            if s]


def service_for(host: str, path: str, services: list = SERVICES) -> dict | None:
    """The service a request is for: on its host, the one with the longest context path the request's
    path is in; with none of them matching, the host's only service (a link outside its path)."""
    host = host.lower().rstrip(".")
    path = path.split("?", 1)[0]
    mine = [s for s in services if s["host"] == host]
    inside = [s for s in mine if not s["path"] or path == s["path"] or path.startswith(s["path"] + "/")]
    if inside:
        return max(inside, key=lambda s: len(s["path"]))
    return mine[0] if len(mine) == 1 else None


def service_refusal(host: str, path: str, services: list = SERVICES) -> str | None:
    """Why a request to Jira's or Confluence's host can't pass: anything but their REST API."""
    host = host.lower().rstrip(".")
    if not any(s["host"] == host for s in services):
        return None
    svc = service_for(host, path, services)
    path = path.split("?", 1)[0]
    if svc and any(path.startswith(svc["path"] + p) for p in REST_PATHS[svc["name"]]):
        return None
    allowed = ", ".join(s["path"] + p for s in services if s["host"] == host for p in REST_PATHS[s["name"]])
    return f"on {host} only the REST API is open ({allowed}…), not {path}"


# ------------------------------------------------------------------ writing to Confluence
# With CONFLUENCE_WRITE_PARENTS, two writes pass, and only in those pages' subtrees:
#   POST <ctx>/rest/api/content        a new page, its one ancestor (the parent) one of them or below
#   PUT  <ctx>/rest/api/content/<id>   a page below them, moved (another ancestor) only to below them;
#                                      or one of those pages itself: its content only, same title, same place
# Where a page is, the proxy asks Confluence itself (with the token), never the request. The body is
# read as strict JSON (no duplicate keys) and what goes on is rebuilt from the checked fields alone,
# so Confluence can't read anything else in it (space, status, restrictions…). Every other write
# (delete, move, copy, attachments, labels, restrictions, v2 API) is refused, and each allowed one
# waits for your approval in the console, whatever EGRESS_NO_APPROVAL or --allow-search say.
WRITE_PARENTS = [p for p in re.split(r"[,\s]+", os.environ.get("CONFLUENCE_WRITE_PARENTS", "")) if p.isdigit()]
WRITE_MAX = 900_000                          # bytes; below stream_large_bodies (1m), so the body is here
UPSTREAM_CA = os.environ.get("EGRESS_UPSTREAM_CA", "/tmp/pibox-ca.pem")   # compose.yaml makes it


class WriteRefused(Exception):
    pass


def write_kind(method: str, path: str, services: list = SERVICES) -> str | None:
    """ "create" or "update" for the two Confluence writes that may pass (checked further on its body),
    None for anything else."""
    confluence = [s for s in services if s["name"] == "confluence"]
    if not WRITE_PARENTS or not confluence:
        return None
    base = confluence[0]["path"] + "/rest/api/content"
    if method == "POST" and path == base:
        return "create"
    if method == "PUT" and re.fullmatch(re.escape(base) + r"/\d+", path):
        return "update"
    return None


def _write_refusal(req) -> str | None:
    """Why a create/update can't pass already from its headers."""
    if "transfer-encoding" in req.headers or "content-encoding" in req.headers:
        return "a write needs a plain body with Content-Length (no chunks, no compression)"
    if "upgrade" in req.headers:
        return "protocol upgrades (WebSocket) are not allowed"
    length = req.headers.get("content-length", "")
    if not length.isdigit() or not 0 < int(length) <= WRITE_MAX:
        return f"a write needs a body of 1 … {WRITE_MAX} bytes"
    if "application/json" not in req.headers.get("content-type", "").lower():
        return "a write's body must be JSON (Content-Type: application/json)"
    return None


def _cafile() -> str | None:
    """What mitmproxy checks servers against: your company's CAs with the public ones (compose.yaml),
    or the public ones alone (certifi, as mitmproxy does)."""
    if os.path.isfile(UPSTREAM_CA):
        return UPSTREAM_CA
    try:
        import certifi
        return certifi.where()
    except ImportError:
        return None


def _lookup(svc: dict, page_id: str) -> dict | None:
    """The page as Confluence has it (with its ancestors and space), None if it doesn't exist.
    Fetched by the proxy itself: directly, or through the upstream proxy as the agent's requests go."""
    url = (f"{'https' if svc['tls'] else 'http'}://{svc['host']}:{svc['port']}{svc['path']}"
           f"/rest/api/content/{page_id}?expand=ancestors,space,version")
    proxies = {}
    if UPSTREAM and not _matches(svc["host"], NO_PROXY):
        proxies = {"http": f"http://{UPSTREAM[1][0]}:{UPSTREAM[1][1]}", "https": f"http://{UPSTREAM[1][0]}:{UPSTREAM[1][1]}"}
    context = ssl.create_default_context(cafile=_cafile())
    opener = urllib.request.build_opener(urllib.request.ProxyHandler(proxies), urllib.request.HTTPSHandler(context=context))
    req = urllib.request.Request(url, headers={"Accept": "application/json", **({"Authorization": svc["auth"]} if svc["auth"] else {})})
    try:
        with opener.open(req, timeout=20) as r:
            return json.loads(r.read())
    except urllib.error.HTTPError as e:
        if e.code == 404:
            return None
        raise WriteRefused(f"Confluence answered {e.code} when the proxy looked up page {page_id}")


def _strict_json(raw: bytes) -> dict:
    def pairs(items):
        keys = [k for k, _ in items]
        if len(keys) != len(set(keys)):
            raise WriteRefused("the JSON body has a key twice")
        return dict(items)
    try:
        data = json.loads(raw.decode("utf-8"), object_pairs_hook=pairs)
    except (ValueError, UnicodeDecodeError) as e:
        raise WriteRefused(f"the body is not JSON: {e}")
    if not isinstance(data, dict):
        raise WriteRefused("the body must be a JSON object")
    return data


def _page_id(value) -> str:
    v = str(value) if isinstance(value, (int, str)) else ""
    if not v.isdigit():
        raise WriteRefused(f"{value!r} is not a page id")
    return v


def _under(page: dict, itself: bool) -> str | None:
    """The allowed page it is below (or is, with itself), None if none."""
    chain = [str(a.get("id", "")) for a in page.get("ancestors") or []] + ([str(page.get("id", ""))] if itself else [])
    return next((p for p in reversed(chain) if p in WRITE_PARENTS), None)


def _existing_page(svc: dict, page_id: str, lookup) -> dict:
    page = lookup(svc, page_id)
    if not page:
        raise WriteRefused(f"page {page_id} doesn't exist, or the token may not see it")
    if page.get("type") != "page" or page.get("status", "current") != "current":
        raise WriteRefused(f"{page_id} is not a current page")
    return page


def _parent(body: dict) -> str | None:
    anc = body.get("ancestors")
    if anc is None:
        return None
    if not isinstance(anc, list) or len(anc) != 1 or not isinstance(anc[0], dict):
        raise WriteRefused('ancestors must be one page: [{"id": "<parent id>"}]')
    return _page_id(anc[0].get("id"))


def _content(body: dict) -> tuple[str, str]:
    title = body.get("title")
    if not isinstance(title, str) or not title.strip() or len(title) > 255:
        raise WriteRefused("a page needs a title (at most 255 characters)")
    storage = (body.get("body") or {}).get("storage") if isinstance(body.get("body"), dict) else None
    if (not isinstance(storage, dict) or storage.get("representation") != "storage"
            or not isinstance(storage.get("value"), str)):
        raise WriteRefused('the text goes in body.storage: {"value": "<p>…</p>", "representation": "storage"}')
    return title, storage["value"]


def _allowed_list() -> str:
    return ", ".join(WRITE_PARENTS)


def check_write(flow: http.HTTPFlow, kind: str, lookup=None, services: list = SERVICES) -> str:
    """Checks a create/update against Confluence and rebuilds its body; returns what it does, in words.
    Raises WriteRefused."""
    lookup = lookup or _lookup
    svc = next(s for s in services if s["name"] == "confluence")
    body = _strict_json(flow.request.content or b"")
    if body.get("type", "page") != "page":
        raise WriteRefused("only pages (type: page) can be written")
    title, value = _content(body)
    out = {"type": "page", "title": title, "body": {"storage": {"value": value, "representation": "storage"}}}
    if kind == "create":
        pid = _parent(body)
        if not pid:
            raise WriteRefused('a new page needs its parent: "ancestors": [{"id": "<parent id>"}]')
        parent = _existing_page(svc, pid, lookup)
        root = _under(parent, itself=True)
        if not root:
            raise WriteRefused(f'page {pid} ("{parent.get("title", "")}") is not one of, or below, the pages '
                               f"the agent may write under ({_allowed_list()})")
        space = (parent.get("space") or {}).get("key", "")
        out |= {"space": {"key": space}, "ancestors": [{"id": pid}]}
        what = f'create "{title}" below "{parent.get("title", "")}" ({pid}) in {space}'
    else:
        page_id = flow.request.path.rsplit("/", 1)[1]
        page = _existing_page(svc, page_id, lookup)
        root = _under(page, itself=False)
        chosen = not root and page_id in WRITE_PARENTS    # one of those pages itself: its content only
        if chosen:
            root = page_id
        if not root:
            raise WriteRefused(f'page {page_id} ("{page.get("title", "")}") is not one of, or below, the pages '
                               f"the agent may write under ({_allowed_list()})")
        current = str(((page.get("ancestors") or [{}])[-1]).get("id", ""))
        if chosen and title != page.get("title"):
            raise WriteRefused(f'page {page_id} is one of the pages the agent may write under: only its content '
                               f'can change, not its title ("{page.get("title", "")}")')
        if chosen and _parent(body) not in (None, current):
            raise WriteRefused(f"page {page_id} is one of the pages the agent may write under: it can't move")
        version = body.get("version")
        number = version.get("number") if isinstance(version, dict) else None
        if not isinstance(number, int) or isinstance(number, bool) or number < 2:
            raise WriteRefused('an update needs the new version: "version": {"number": <current + 1>}')
        out |= {"id": page_id, "space": {"key": (page.get("space") or {}).get("key", "")}, "version": {"number": number}}
        message = version.get("message")
        if isinstance(message, str) and message.strip():
            out["version"]["message"] = message[:500]
        what = f'change "{page.get("title", "")}" ({page_id}) to version {number}'
        if title != page.get("title"):
            what += f', new title "{title}"'
        pid = _parent(body)
        if pid and pid != current:
            if pid == page_id:
                raise WriteRefused("a page can't be its own parent")
            parent = _existing_page(svc, pid, lookup)
            if not _under(parent, itself=True) or page_id in [str(a.get("id")) for a in parent.get("ancestors") or []]:
                raise WriteRefused(f"page {page_id} can move only to below the pages the agent may write under "
                                   f"({_allowed_list()}), not below itself")
            out["ancestors"] = [{"id": pid}]
            what += f', moved below "{parent.get("title", "")}" ({pid})'
    flow.request.content = json.dumps(out, ensure_ascii=False).encode()
    flow.request.headers["Content-Type"] = "application/json"
    return f"Confluence: {what} (allowed below {root})"


LOG_FILE = os.environ.get("EGRESS_LOG") or os.path.expanduser("~/.mitmproxy/egress.log")
log = logging.getLogger("egress")


def _audit(level: int, message: str) -> None:
    log.log(level, message)                       # shown in the console's event log
    try:
        with open(LOG_FILE, "a", encoding="utf-8") as f:
            f.write(time.strftime("%Y-%m-%d %H:%M:%S ") + message + "\n")
    except OSError:
        pass


def _matches(host: str, domains: set) -> bool:
    host = host.lower().rstrip(".")
    return any(host == d or host.endswith("." + d) for d in domains)


def _private(host: str) -> bool:
    """True if the host is or resolves to a non-public address (LAN, loopback, metadata, Docker)."""
    try:
        infos = socket.getaddrinfo(host, None)
    except socket.gaierror:
        return False                      # unresolvable here: only the upstream proxy can reach it
    return any(not ipaddress.ip_address(info[4][0].split("%")[0]).is_global for info in infos)


def _violation(host: str, port: int) -> str | None:
    host = host.lower().rstrip(".")
    if port not in ALLOWED_PORTS:
        return f"port {port} not allowed"
    if _matches(host, DENY):
        return f"{host} is denied"
    if _matches(host, ALLOW_PRIVATE):
        return None
    if ALLOW_ONLY and not _matches(host, ALLOW_ONLY):
        return f"{host} is not in EGRESS_ALLOW_ONLY"
    if _private(host):
        return f"{host} is a private/internal address"
    return None


def _block(flow: http.HTTPFlow, status: int, reason: str) -> None:
    flow.metadata["egress"] = "blocked"
    _audit(logging.WARNING, f"BLOCKED {flow.request.method} {flow.request.pretty_url}: {reason}")
    flow.response = http.Response.make(status, f"egress policy: {reason}\n".encode(),
                                       {"Content-Type": "text/plain"})


def running() -> None:
    # Tunnels to EGRESS_TUNNEL hosts pass through as they are: mitmproxy doesn't decrypt them.
    if TUNNEL:
        ctx.options.update(ignore_hosts=[rf"^(.+\.)?{re.escape(d)}:\d+$" for d in sorted(TUNNEL)])


def _internal(flow) -> bool:
    """A connection to the internal direct listener (see DIRECT): checked already, pass it on."""
    if not (UPSTREAM and DIRECT):
        return False
    sock = flow.client_conn.sockname or ("", 0)
    peer = str((flow.client_conn.peername or ("",))[0]).removeprefix("::ffff:")
    return (getattr(flow.client_conn.proxy_mode, "type_name", "") == "regular" and sock[1] == DIRECT[1][1]
            and peer.startswith("127."))


def _route(flow, host: str, tunnel: bool = False) -> None:
    """Decided per request; nothing is connected yet (lazy). In upstream mode mitmproxy hands every
    CONNECT to its upstream-proxy layer, which needs a proxy (`via`): a tunnel to an
    UPSTREAM_NO_PROXY host therefore goes to the internal direct listener, which connects directly."""
    if not UPSTREAM:
        return
    if not _matches(host, NO_PROXY):
        flow.server_conn.via = UPSTREAM
    elif tunnel:
        if not DIRECT:
            _audit(logging.WARNING, f"{host} is in UPSTREAM_NO_PROXY but EGRESS_DIRECT_PORT is not set: "
                                    f"the tunnel goes through the upstream proxy")
            flow.server_conn.via = UPSTREAM
        else:
            flow.server_conn.via = DIRECT
    else:
        flow.server_conn.via = None


def http_connect(flow: http.HTTPFlow) -> None:
    if _internal(flow):
        return
    req = flow.request
    if not _matches(req.host, TUNNEL):
        return _block(flow, 403, "encrypted tunnels (CONNECT) are not allowed; request http:// URLs through this proxy")
    if req.port not in ALLOWED_PORTS:
        return _block(flow, 403, f"port {req.port} not allowed")
    if _matches(req.host, DENY):
        return _block(flow, 403, f"{req.host} is denied")
    flow.metadata["egress"] = "tunnel"
    _route(flow, req.host, tunnel=True)
    _tunnels[flow.client_conn.peername] = {"host": req.host, "port": req.port, "asked": time.time(), "connected": 0.0}
    _audit(logging.INFO, f"TUNNEL {req.host}:{req.port}")


HTTPS_HEADER = "X-Pibox-Https"


def _wants_https(req: http.Request) -> bool:
    """The agent's web tools ask for an https:// page as plain "GET http://host/path" (so its method
    can be checked here) with X-Pibox-Https: 1: the request then leaves as HTTPS to port 443 (or the
    port given). Without this the site would only see plain HTTP and redirect to https://, which
    the client could follow only through a tunnel, and tunnels are refused."""
    if req.headers.pop(HTTPS_HEADER, "") != "1" or req.scheme != "http":
        return False
    if req.port == 80:
        req.port = 443
    return True


WEB_TOKENS = os.environ.get("EGRESS_WEB_TOKENS", "")
TOKEN_HEADER = "X-Pibox-Web-Token"


def _token_allowed(req: http.Request) -> bool:
    """pibox run --allow-search: the run's token is a file in EGRESS_WEB_TOKENS (only the proxy sees that
    folder; pibox deletes the file when the run ends), and its requests carry it in X-Pibox-Web-Token.
    They pass without approval; every other rule still holds. The header never leaves the proxy."""
    token = req.headers.pop(TOKEN_HEADER, "")
    return bool(WEB_TOKENS and re.fullmatch(r"[0-9a-f]{32}", token)
                and os.path.isfile(os.path.join(WEB_TOKENS, token)))


def requestheaders(flow: http.HTTPFlow) -> None:
    if _internal(flow):
        return
    req = flow.request
    allowed = _token_allowed(req)             # first: the header goes, whatever is decided
    svc = service_for(req.host, req.path)
    write = write_kind(req.method.upper(), req.path) if svc and svc["name"] == "confluence" else None
    if write:
        reason = _write_refusal(req)
        if reason:
            return _block(flow, 400, reason)
    elif req.method.upper() not in ALLOWED_METHODS:
        if svc and svc["name"] == "confluence" and WRITE_PARENTS:
            return _block(flow, 405, f"method {req.method} not allowed here: GET/HEAD, and to write pages only "
                                     "POST <context path>/rest/api/content and PUT …/rest/api/content/<id>")
        return _block(flow, 405, f"method {req.method} not allowed (GET/HEAD only)")
    elif req.headers.get("content-length", "0") not in ("", "0") or "transfer-encoding" in req.headers:
        return _block(flow, 400, "request bodies are not allowed")
    if "upgrade" in req.headers:
        return _block(flow, 400, "protocol upgrades (WebSocket) are not allowed")
    https = _wants_https(req)
    reason = _violation(req.host, req.port) or service_refusal(req.host, req.path)
    if reason:
        return _block(flow, 403, reason)
    _route(flow, req.host)
    if https:                                 # the site gets HTTPS, the agent stays on plain HTTP to us
        req.scheme = "https"
        req.authority = ""                    # inside the TLS connection: "GET /path", not the proxy form
    if UPSTREAM and _matches(req.host, NO_PROXY):
        req.authority = ""                    # direct: send "GET /path", not the proxy form
    if svc:                                   # Jira, Confluence: the proxy logs in, the agent never can
        req.headers.pop("Authorization", None)
        if svc["tls"]:                        # the agent speaks plain HTTP to us; the service gets HTTPS
            req.scheme, req.port = "https", svc["port"]
            req.authority = ""                # inside the TLS connection: "GET /path", not the proxy form
        if svc["auth"]:
            req.headers["Authorization"] = svc["auth"]
        flow.metadata[svc["name"]] = True
    if write:                                 # checked with its body (request below), then asked
        flow.metadata["confluence_write"] = write
        return
    if _matches(req.host, NO_APPROVAL):
        _audit(logging.INFO, f"ALLOW {req.method} {req.pretty_url}")
    elif allowed:
        _audit(logging.INFO, f"ALLOW {req.method} {req.pretty_url} (pibox run --allow-search)")
    else:
        _audit(logging.INFO, f"ASK {req.method} {req.pretty_url}")
        flow.intercept()                  # waits in the console until you resume (a) or kill (x) it


async def request(flow: http.HTTPFlow) -> None:
    """A Confluence write, its body here now: checked against where the page is, then always asked."""
    kind = flow.metadata.get("confluence_write")
    if not kind or flow.response:
        return
    try:
        what = await asyncio.to_thread(check_write, flow, kind)
    except WriteRefused as e:
        return _block(flow, 403, f"Confluence write refused: {e}")
    except Exception as e:                    # Confluence unreachable from here, a bad answer…
        return _block(flow, 502, f"the proxy couldn't check this Confluence write: {e}")
    flow.comment = what
    _audit(logging.INFO, f"ASK WRITE {flow.request.method} {flow.request.pretty_url}: {what}")
    flow.intercept()                          # always: writes never pass without you


def response(flow: http.HTTPFlow) -> None:
    if flow.metadata.get("egress") not in ("blocked", "tunnel"):
        _audit(logging.INFO, f"DONE {flow.response.status_code} {flow.request.method} {flow.request.pretty_url}")


def error(flow: http.HTTPFlow) -> None:
    _audit(logging.INFO, f"FAILED {flow.request.method} {flow.request.pretty_url}: {flow.error}")


# Tunnels are opaque, so the journal says how each went. With an upstream proxy the server
# connection is the one to that proxy (which is then asked to CONNECT to the repository), so each
# tunnel is matched to its connection by the client's address.
_tunnels: dict = {}  # client address -> {"host", "port", "asked", "connected"}


def _tunnel_of(data):
    return _tunnels.get(getattr(data.client, "peername", None))


def _how(server) -> str:
    """ "directly" or "via the upstream proxy host:port" (server specs are (scheme, (host, port)))."""
    via = server.via[1] if getattr(server, "via", None) else None
    if DIRECT and via and tuple(via) == DIRECT[1]:
        return "directly"
    if not via and UPSTREAM and tuple(server.address or ()) == tuple(UPSTREAM[1]):
        via = UPSTREAM[1]
    return f"via the upstream proxy {via[0]}:{via[1]}" if via else "directly"


def server_connected(data) -> None:
    t = _tunnel_of(data)
    if t:
        t["connected"] = time.time()
        how = _how(data.server)
        what = (f"connected to the upstream proxy {how.split()[-1]}, which was asked to CONNECT to "
                f"{t['host']}:{t['port']}" if how != "directly" else f"{t['host']}:{t['port']} directly")
        _audit(logging.INFO, f"TUNNEL CONNECTED {t['host']}:{t['port']}: {what}, after {t['connected'] - t['asked']:.1f}s")


def server_connect_error(data) -> None:
    t = _tunnels.pop(getattr(data.client, "peername", None), None)
    target = f"{t['host']}:{t['port']}" if t else ":".join(map(str, data.server.address or ()))
    _audit(logging.WARNING, f"CONNECT FAILED {target} {_how(data.server)}: {data.server.error}")


def _closed(t: dict, by: str) -> None:
    now = time.time()
    if t["connected"]:
        _audit(logging.INFO, f"TUNNEL CLOSED {t['host']}:{t['port']} after {now - t['asked']:.1f}s")
    else:
        _audit(logging.WARNING, f"TUNNEL ABANDONED {t['host']}:{t['port']} after {now - t['asked']:.1f}s: the "
                                f"{by} gave up while the connection {'to the upstream proxy ' if UPSTREAM else ''}"
                                f"was still being made")


def server_disconnected(data) -> None:
    t = _tunnels.pop(getattr(data.client, "peername", None), None)
    if t:
        _closed(t, "server")


def client_disconnected(client) -> None:
    t = _tunnels.pop(getattr(client, "peername", None), None)
    if t:
        _closed(t, "client")


def tcp_start(flow: tcp.TCPFlow) -> None:
    host, port = flow.server_conn.address or ("", 0)
    if _matches(host, TUNNEL) and port in ALLOWED_PORTS:   # the inside of an allowed tunnel
        return
    _audit(logging.WARNING, f"BLOCKED raw TCP to {flow.server_conn.address}")
    flow.kill()


def udp_start(flow: udp.UDPFlow) -> None:
    _audit(logging.WARNING, f"BLOCKED UDP to {flow.server_conn.address}")
    flow.kill()
