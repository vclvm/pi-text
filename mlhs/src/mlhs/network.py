"""How mlhs reaches the outside: one place for the proxy and the certificates, used by every client
(router, Jira, Confluence, web).

Certificates (network.ca_certs): "" = the system's trust store through `truststore` (on macOS the
Keychain, where IT installs a company's CA, which Python's own bundle doesn't know); a PEM file =
those plus the public ones; off = only the public CAs bundled with Python (certifi).
Proxy (network.proxy): every request through it except network.no_proxy hosts (subdomains
included); without it, httpx honours HTTPS_PROXY/NO_PROXY of the environment.
"""

from __future__ import annotations

import ssl

import httpx

from .config import Config, ConfigError


def ssl_context(ca_certs: str) -> ssl.SSLContext | bool:
    if ca_certs == "off":
        return True                                      # httpx's default: certifi
    if ca_certs:
        try:
            ctx = ssl.create_default_context()
            import certifi
            ctx.load_verify_locations(certifi.where())
            ctx.load_verify_locations(ca_certs)
        except (OSError, ssl.SSLError) as e:
            raise ConfigError(f"network.ca_certs: can't load {ca_certs}: {e}") from None
        return ctx
    try:
        import truststore
    except ImportError:
        return True
    return truststore.SSLContext(ssl.PROTOCOL_TLS_CLIENT)


def _bypass(host: str) -> list[str]:
    host = host.strip().lstrip("*").lstrip(".")
    return [f"all://{host}", f"all://*.{host}"] if host else []


def client_options(cfg: Config, sync: bool = False) -> dict:
    """Keyword arguments for httpx.AsyncClient (sync: httpx.Client, which the tools use)."""
    verify = ssl_context(cfg.ca_certs)
    transport = httpx.HTTPTransport if sync else httpx.AsyncHTTPTransport
    options: dict = {"verify": verify}
    if cfg.proxy:
        mounts: dict = {"all://": transport(proxy=cfg.proxy, verify=verify)}
        for host in cfg.no_proxy:
            for pattern in _bypass(host):
                mounts[pattern] = transport(verify=verify)
        options["mounts"] = mounts
        options["trust_env"] = False
    return options
