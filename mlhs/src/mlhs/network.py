"""How mlhs reaches the outside: one place for the proxy and the certificates, used by every client
(router, Jira, Confluence, web).

Certificates (network.ca_certs):
  ""        the system's trust store through `truststore` (on macOS the Keychain, where IT installs a
            company's CA, which Python's own bundle doesn't know)
  a file    your company's CA certificates (.crt, .pem, .cer: PEM text or binary DER, one or many) plus
            the public CAs
  a folder  every .crt, .pem and .cer file in it, plus the public CAs
  off       only the public CAs bundled with Python (certifi)

Proxy (network.proxy): decided per host, not by a list. A host that resolves to an internal address
(LAN, VPN, localhost, link-local) or has no domain (a single name) is reached directly; any other,
and one the Mac can't resolve itself, through the proxy. network.no_proxy (not asked by `mlhs init`)
names hosts to reach directly anyway. Without a proxy, httpx honours HTTPS_PROXY/NO_PROXY of the
environment.
"""

from __future__ import annotations

import asyncio
import ipaddress
import os
import socket
import ssl
from pathlib import Path

import httpx

from .config import Config, ConfigError

CA_SUFFIXES = (".crt", ".pem", ".cer")


# ---------------------------------------------------------------------------- certificates

def _certificates(path: Path) -> list[bytes | str]:
    """The certificates of a file: PEM text (any number) or one DER certificate."""
    try:
        data = path.read_bytes()
    except OSError as e:
        raise ConfigError(f"network.ca_certs: can't read {path}: {e.strerror or e}") from None
    if b"-----BEGIN CERTIFICATE-----" in data:
        return [data.decode("ascii", errors="ignore")]
    if data[:1] == b"\x30":                                # DER: an ASN.1 sequence
        return [data]
    raise ConfigError(f"{path} holds no certificate (neither PEM text nor DER)")


def ca_files(ca_certs: str) -> list[Path]:
    path = Path(os.path.expanduser(ca_certs))
    if path.is_dir():
        try:
            files = sorted(p for p in path.iterdir() if p.suffix.lower() in CA_SUFFIXES and p.is_file())
        except OSError as e:
            raise ConfigError(f"network.ca_certs: can't read {path}: {e.strerror or e}") from None
        if not files:
            raise ConfigError(f"network.ca_certs: no .crt, .pem or .cer file in {path}")
        return files
    if not path.is_file():
        raise ConfigError(f"network.ca_certs: {path} doesn't exist")
    return [path]


def load_ca(ctx: ssl.SSLContext, ca_certs: str) -> int:
    """Add the company's certificates to ctx; returns how many the context holds now."""
    for path in ca_files(ca_certs):
        for cert in _certificates(path):
            try:
                ctx.load_verify_locations(cadata=cert)
            except (ssl.SSLError, ValueError) as e:
                raise ConfigError(f"network.ca_certs: can't load {path}: {e}") from None
    return len(ctx.get_ca_certs())


def ssl_context(ca_certs: str) -> ssl.SSLContext | bool:
    if ca_certs == "off":
        return True                                      # httpx's default: certifi
    if ca_certs:
        ctx = ssl.create_default_context()
        import certifi
        ctx.load_verify_locations(certifi.where())
        load_ca(ctx, ca_certs)
        return ctx
    try:
        import truststore
    except ImportError:
        return True
    return truststore.SSLContext(ssl.PROTOCOL_TLS_CLIENT)


def describe_ca(ca_certs: str) -> str:
    """For `mlhs init`: what the setting loads, or ConfigError."""
    if ca_certs in ("", "off"):
        return "the system's certificates" if not ca_certs else "only the public CAs"
    files = ca_files(ca_certs)
    own = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    n = load_ca(own, ca_certs)
    return f"{n} certificate(s) from {len(files)} file(s)"


# ---------------------------------------------------------------------------- the proxy

def _matches(host: str, patterns) -> bool:
    host = host.lower().rstrip(".")
    for p in patterns or ():
        p = str(p).lower().strip().lstrip("*").lstrip(".")
        if p and (host == p or host.endswith("." + p)):
            return True
    return False


def _internal(address: str) -> bool:
    ip = ipaddress.ip_address(address.split("%")[0])
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped:
        ip = ip.ipv4_mapped
    return not ip.is_global


def resolve(host: str) -> list[str]:
    try:
        return sorted({i[4][0] for i in socket.getaddrinfo(host, None, type=socket.SOCK_STREAM)})
    except (socket.gaierror, UnicodeError, OSError):
        return []


class Route:
    """Direct or through the proxy, per host (cached)."""

    def __init__(self, no_proxy=(), resolver=resolve):
        self.no_proxy, self.resolver = list(no_proxy or ()), resolver
        self.cache: dict[str, bool] = {}

    def direct(self, host: str) -> bool:
        host = (host or "").lower().rstrip(".")
        if host in self.cache:
            return self.cache[host]
        if not host or host == "localhost" or "." not in host or _matches(host, self.no_proxy):
            answer = True
        else:
            try:
                answer = _internal(host)                       # an address written as the host
            except ValueError:
                addresses = self.resolver(host)
                answer = bool(addresses) and any(_internal(a) for a in addresses)
        self.cache[host] = answer
        return answer


class ProxyTransport(httpx.BaseTransport):
    def __init__(self, proxy: str, verify, route: Route):
        self.route = route
        self.plain = httpx.HTTPTransport(verify=verify)
        self.proxied = httpx.HTTPTransport(proxy=proxy, verify=verify)

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        way = self.plain if self.route.direct(request.url.host) else self.proxied
        return way.handle_request(request)

    def close(self) -> None:
        self.plain.close()
        self.proxied.close()


class AsyncProxyTransport(httpx.AsyncBaseTransport):
    def __init__(self, proxy: str, verify, route: Route):
        self.route = route
        self.plain = httpx.AsyncHTTPTransport(verify=verify)
        self.proxied = httpx.AsyncHTTPTransport(proxy=proxy, verify=verify)

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        host = request.url.host
        direct = self.route.cache.get(host.lower().rstrip("."))
        if direct is None:                                  # resolving blocks: off the event loop
            direct = await asyncio.to_thread(self.route.direct, host)
        return await (self.plain if direct else self.proxied).handle_async_request(request)

    async def aclose(self) -> None:
        await self.plain.aclose()
        await self.proxied.aclose()


def client_options(cfg: Config, sync: bool = False, route: Route | None = None) -> dict:
    """Keyword arguments for httpx.AsyncClient (sync: httpx.Client, which the tools use)."""
    verify = ssl_context(cfg.ca_certs)
    options: dict = {"verify": verify}
    if cfg.proxy:
        route = route or Route(cfg.no_proxy)
        options["transport"] = (ProxyTransport if sync else AsyncProxyTransport)(cfg.proxy, verify, route)
        options["trust_env"] = False
    return options
