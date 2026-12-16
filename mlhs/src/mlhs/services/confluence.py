"""Confluence pages as text for the model. REST API v1 (/rest/api/content): Server, Data Center and
Cloud (under /wiki) all have it. Pages come in the storage format (XHTML with ac:/ri: macros),
turned into Markdown-like text here.
"""

from __future__ import annotations

import html
import re
from urllib.parse import parse_qs, unquote_plus, urlsplit

EXPAND = "body.storage,space,version,ancestors,children.page"
PAGE_CHARS = 40000
SEARCH_LIMIT = 10
MAX_SEARCH = 25


def page_ref(text: str) -> dict | None:
    """{"id"} or {"space", "title"} from an id, a page URL (any of Confluence's forms) or SPACE:Title."""
    s = text.strip()
    if re.fullmatch(r"\d+", s):
        return {"id": s}
    if re.match(r"^https?://", s, re.I):
        u = urlsplit(s)
        q = parse_qs(u.query)
        page_id = (q.get("pageId") or [None])[0]
        if not page_id:
            m = re.search(r"/pages/(\d+)(?:/|$)", u.path)
            page_id = m.group(1) if m else None
        if page_id and page_id.isdigit():
            return {"id": page_id}
        m = re.search(r"/display/([^/]+)/([^/]+)/?$", u.path)
        if m:
            return {"space": unquote_plus(m.group(1)), "title": unquote_plus(m.group(2))}
        if q.get("spaceKey") and q.get("title"):
            return {"space": q["spaceKey"][0], "title": q["title"][0]}
        return None
    m = re.fullmatch(r"([A-Za-z0-9_~-]+):(.+)", s, re.S)
    return {"space": m.group(1), "title": m.group(2).strip()} if m else None


def page_request(ref: dict) -> tuple[str, dict]:
    if "id" in ref:
        return f"/rest/api/content/{ref['id']}", {"expand": EXPAND}
    return "/rest/api/content", {"type": "page", "spaceKey": ref["space"], "title": ref["title"], "expand": EXPAND}


def _quote(s: str) -> str:
    return '"' + s.replace("\\", "\\\\").replace('"', '\\"') + '"'


def search_cql(query: str, space: str = "", cql: bool = False) -> str:
    own = query.strip() if cql else f"type = page AND (title ~ {_quote(query.strip())} OR text ~ {_quote(query.strip())})"
    return f"space = {_quote(space.strip())} AND ({own})" if space and space.strip() else own


def search_request(cql: str, limit: int) -> tuple[str, dict]:
    return "/rest/api/content/search", {"cql": cql, "limit": max(1, min(limit, MAX_SEARCH)), "expand": "space,version"}


def _attr(tag: str, name: str) -> str:
    m = re.search(rf'{name}="([^"]*)"', tag)
    return m.group(1) if m else ""


def storage_to_text(xml: str) -> str:
    """The storage format as text: headings, lists, tables, code and links kept readable."""
    code: list[str] = []

    def keep(text: str) -> str:
        code.append(text)
        return f"\0{len(code) - 1}\0"

    def code_macro(m: re.Match) -> str:
        inner = m.group(2)
        lang = re.search(r'<ac:parameter\b[^>]*ac:name="language"[^>]*>([^<]*)</ac:parameter>', inner, re.I)
        body = re.search(r"<ac:plain-text-body>\s*<!\[CDATA\[(.*?)\]\]>\s*</ac:plain-text-body>", inner, re.I | re.S)
        text = (body.group(1) if body else "").rstrip("\n")
        fence = "```" + (lang.group(1) if lang else "") + "\n" + text + "\n```"
        return "\n" + keep(fence) + "\n"

    def link(m: re.Match) -> str:
        inner = m.group(1)
        lm = re.search(r"<ac:(?:plain-text-)?link-body>(.*?)</ac:(?:plain-text-)?link-body>", inner, re.I | re.S)
        label = re.sub(r"<[^>]+>", "", lm.group(1)) if lm else ""
        target = re.search(r"<ri:(page|attachment|user|space)\b[^>]*>", inner, re.I)
        if not target:
            return label
        what, tag = target.group(1).lower(), target.group(0)
        name = (_attr(tag, "ri:content-title") if what == "page" else _attr(tag, "ri:filename") if what == "attachment"
                else _attr(tag, "ri:space-key") if what == "space"
                else _attr(tag, "ri:username") or _attr(tag, "ri:userkey") or _attr(tag, "ri:account-id"))
        if what == "user":
            return f"@{label or name}"
        return f"[{label or name}{f' → {name}' if label and label != name else ''}]"

    def anchor(m: re.Match) -> str:
        href, text = m.group(1), re.sub(r"<[^>]+>", "", m.group(2)).strip()
        return f"[{text}]({href})" if text and text != href else href

    s = re.sub(r'<ac:structured-macro\b[^>]*ac:name="(code|noformat)"[^>]*>(.*?)</ac:structured-macro>', code_macro,
               xml, flags=re.I | re.S)
    s = re.sub(r"<!\[CDATA\[(.*?)\]\]>", lambda m: m.group(1).replace("&", "&amp;").replace("<", "&lt;"), s, flags=re.S)
    s = re.sub(r'<ac:structured-macro\b[^>]*ac:name="(info|note|warning|tip|panel|expand)"[^>]*>',
               lambda m: f"\n**{m.group(1)}:** ", s, flags=re.I)
    s = re.sub(r"<ac:parameter\b.*?</ac:parameter>", "", s, flags=re.I | re.S)
    s = re.sub(r"<ac:link\b[^>]*>(.*?)</ac:link>", link, s, flags=re.I | re.S)
    s = re.sub(r"<ac:image\b.*?</ac:image>",
               lambda m: f"[image {_attr(m.group(0), 'ri:filename') or _attr(m.group(0), 'ri:value')}]", s, flags=re.I | re.S)
    s = re.sub(r"<ac:emoticon\b[^>]*/>", "", s, flags=re.I)
    s = re.sub(r'<a\b[^>]*href="([^"]*)"[^>]*>(.*?)</a>', anchor, s, flags=re.I | re.S)
    s = re.sub(r"<h([1-6])\b[^>]*>", lambda m: "\n\n" + "#" * int(m.group(1)) + " ", s, flags=re.I)
    s = re.sub(r"</h[1-6]>", "\n\n", s, flags=re.I)
    s = re.sub(r"<li\b[^>]*>", "\n- ", s, flags=re.I)
    s = re.sub(r"<(strong|b)\b[^>]*>(.*?)</\1>", r"**\2**", s, flags=re.I | re.S)
    s = re.sub(r"<code\b[^>]*>(.*?)</code>", r"`\1`", s, flags=re.I | re.S)
    s = re.sub(r"<tr\b[^>]*>", "\n|", s, flags=re.I)
    s = re.sub(r"</t[hd]>", " |", s, flags=re.I)
    s = re.sub(r"<t[hd]\b[^>]*>", " ", s, flags=re.I)
    s = re.sub(r"<br\s*/?>", "\n", s, flags=re.I)
    s = re.sub(r"</(p|div|table|ul|ol|blockquote|ac:rich-text-body)>", "\n", s, flags=re.I)
    s = re.sub(r"<task-status>([^<]*)</task-status>", lambda m: "[x] " if m.group(1) == "complete" else "[ ] ", s, flags=re.I)
    s = re.sub(r"<[^>]+>", "", s)
    s = html.unescape(s)
    s = re.sub(r"[ \t]+\n", "\n", s)
    s = re.sub(r"[ \t]{2,}", " ", s)
    s = re.sub(r"\n{3,}", "\n\n", s).strip()
    return re.sub(r"\0(\d+)\0", lambda m: code[int(m.group(1))], s)


def _cut(s: str, n: int) -> str:
    return s if len(s) <= n else f"{s[:n]}\n… [cut, {len(s)} chars]"


def format_page(page: dict, web_base: str) -> str:
    out = [f"# {page.get('title') or '(untitled)'}"]
    space = page.get("space") or {}
    version = page.get("version") or {}
    by = (version.get("by") or {}).get("displayName")
    meta = [("Space", f"{space.get('name') or ''} ({space.get('key') or ''})" if space else ""),
            ("Id", page.get("id")), ("Version", version.get("number")),
            ("Updated", f"{str(version.get('when') or '')[:10]}{f' by {by}' if by else ''}")]
    out.append(" | ".join(f"{k}: {v}" for k, v in meta if v and str(v).strip()))
    link = (page.get("_links") or {}).get("webui")
    if link:
        out.append(f"URL: {web_base}{link}")
    ancestors = page.get("ancestors") or []
    if ancestors:
        out.append(f"Path: {' › '.join(a.get('title', '') for a in ancestors)} › {page.get('title')}")
    children = ((page.get("children") or {}).get("page") or {}).get("results") or []
    if children:
        out.append("Child pages: " + ", ".join(f"{c.get('title')} ({c.get('id')})" for c in children))
    body = ((page.get("body") or {}).get("storage") or {}).get("value") or ""
    out += ["", _cut(storage_to_text(body) or "(empty page)", PAGE_CHARS)]
    return "\n".join(out)


def format_results(result: dict, web_base: str, cql: str) -> str:
    items = (result or {}).get("results") or []
    if not items:
        return f"No Confluence pages found for: {cql}"
    total = result.get("totalSize") or result.get("size") or len(items)
    lines = []
    for p in items:
        when = str((p.get("version") or {}).get("when") or "")[:10]
        link = (p.get("_links") or {}).get("webui")
        lines.append(f"- {p.get('title')} | id {p.get('id')} | space {(p.get('space') or {}).get('key') or '?'}"
                     + (f" | updated {when}" if when else "") + (f" | {web_base}{link}" if link else ""))
    head = f"Confluence: {len(items)}{f' of {total}' if total > len(items) else ''} result(s) for: {cql}"
    return "\n".join([head, *lines])
