/**
 * Confluence pages as text for the model (confluence.ts wires this into Pi; this folder has no
 * index.ts, so Pi doesn't load it as an extension). REST API v1 (/rest/api/content): Confluence
 * Server, Data Center and Cloud (under /wiki) all have it. Pages come in the storage format (XHTML
 * with ac:/ri: macros), turned into Markdown-like text here.
 */

import { unreachable } from "./unreachable.ts";

export const EXPAND = "body.storage,space,version,ancestors,children.page";
const PAGE_CHARS = 40000;
export const SEARCH_LIMIT = 10;
export const MAX_SEARCH = 25;

/** The address the agent asks for: always plain http:// to the filtering proxy, which goes on with
 *  HTTPS when confluence_url says so, and adds the token. Keeps a context path (https://corp/wiki). */
export function apiUrl(baseUrl: string, path: string): string {
  const base = new URL(baseUrl);
  return `http://${base.host}${base.pathname.replace(/\/+$/, "")}${path}`;
}

/** The base as people see it, for links: https://corp/wiki. */
export const webBase = (baseUrl: string) => {
  const u = new URL(baseUrl);
  return `${u.origin}${u.pathname.replace(/\/+$/, "")}`;
};

export type PageRef = { id: string } | { space: string; title: string };

/** A page from what the model has: an id, a URL of the page (any of Confluence's forms), or
 *  "SPACE:Title". null: none of those. */
export function pageRef(input: string): PageRef | null {
  const s = input.trim();
  if (/^\d+$/.test(s)) return { id: s };
  let url: URL | null = null;
  if (/^https?:\/\//i.test(s)) try { url = new URL(s); } catch { /* not a URL */ }   // "DEV: Title" parses as one
  if (url) {
    const id = url.searchParams.get("pageId") ?? url.pathname.match(/\/pages\/(\d+)(?:\/|$)/)?.[1];
    if (id && /^\d+$/.test(id)) return { id };
    const display = url.pathname.match(/\/display\/([^/]+)\/([^/]+)\/?$/);
    if (display) return { space: decodeURIComponent(display[1]), title: decodeURIComponent(display[2].replace(/\+/g, " ")) };
    const spaceKey = url.searchParams.get("spaceKey"), title = url.searchParams.get("title");
    if (spaceKey && title) return { space: spaceKey, title };
    return null;
  }
  const m = s.match(/^([A-Za-z0-9_~-]+):(.+)$/);
  return m ? { space: m[1], title: m[2].trim() } : null;
}

/** The API path that reads the page. */
export function pagePath(ref: PageRef): string {
  if ("id" in ref) return `/rest/api/content/${ref.id}?expand=${EXPAND}`;
  return `/rest/api/content?type=page&spaceKey=${encodeURIComponent(ref.space)}` +
    `&title=${encodeURIComponent(ref.title)}&expand=${EXPAND}`;
}

const quote = (s: string) => `"${s.replace(/\\/g, "\\\\").replace(/"/g, '\\"')}"`;

/** CQL for a search: the model's own CQL, or words searched in the text and titles. */
export function searchCql(query: string, space?: string, cql = false): string {
  const own = cql ? query.trim() : `type = page AND (title ~ ${quote(query.trim())} OR text ~ ${quote(query.trim())})`;
  return space?.trim() ? `space = ${quote(space.trim())} AND (${own})` : own;
}

export const searchPath = (cql: string, limit: number) =>
  `/rest/api/content/search?cql=${encodeURIComponent(cql)}&limit=${Math.max(1, Math.min(limit, MAX_SEARCH))}&expand=space,version`;

const entities = (s: string) => s
  .replace(/&nbsp;/g, " ").replace(/&lt;/g, "<").replace(/&gt;/g, ">").replace(/&quot;/g, '"')
  .replace(/&#39;|&apos;/g, "'").replace(/&mdash;/g, "—").replace(/&ndash;/g, "–").replace(/&hellip;/g, "…")
  .replace(/&laquo;/g, "«").replace(/&raquo;/g, "»")
  .replace(/&#x([0-9a-f]+);/gi, (_, h) => String.fromCodePoint(parseInt(h, 16)))
  .replace(/&#(\d+);/g, (_, d) => String.fromCodePoint(Number(d)))
  .replace(/&amp;/g, "&");

const attr = (tag: string, name: string) => tag.match(new RegExp(`${name}="([^"]*)"`))?.[1] ?? "";

/** The storage format as text: headings, lists, tables, code and links kept readable. */
export function storageToText(xml: string): string {
  const code: string[] = [];
  const keep = (text: string) => `\u0000${code.push(text) - 1}\u0000`;   // code stays as it is written
  let s = xml
    // code and noformat macros: their body as a fenced block
    .replace(/<ac:structured-macro\b[^>]*ac:name="(code|noformat)"[^>]*>([\s\S]*?)<\/ac:structured-macro>/gi, (_, _n, inner) => {
      const lang = inner.match(/<ac:parameter\b[^>]*ac:name="language"[^>]*>([^<]*)<\/ac:parameter>/i)?.[1] ?? "";
      const body = inner.match(/<ac:plain-text-body>\s*<!\[CDATA\[([\s\S]*?)\]\]>\s*<\/ac:plain-text-body>/i)?.[1] ?? "";
      return `\n${keep(`\`\`\`${lang}\n${body.replace(/\n+$/, "")}\n\`\`\``)}\n`;
    })
    // the table of contents: a marker of its own, so the model knows it is there (and how to keep it)
    .replace(/<ac:structured-macro\b[^>]*ac:name="toc"[^>]*?(?:\/>|>([\s\S]*?)<\/ac:structured-macro>)/gi, (_, inner = "") => {
      const params = [...inner.matchAll(/<ac:parameter\b[^>]*ac:name="([^"]+)"[^>]*>([^<]*)<\/ac:parameter>/gi)]
        .map(([, name, v]) => { const value = entities(v); return ` ${name}=${/[\s"\]]/.test(value) || !value ? `"${value.replace(/"/g, "")}"` : value}`; });
      return `\n${keep(`[TOC${params.join("")}]`)}\n`;
    })
    .replace(/<!\[CDATA\[([\s\S]*?)\]\]>/g, (_, t) => t.replace(/&/g, "&amp;").replace(/</g, "&lt;"))
    // panels (info, note, warning…): a label, then their body
    .replace(/<ac:structured-macro\b[^>]*ac:name="(info|note|warning|tip|panel|expand)"[^>]*>/gi, (_, n) => `\n**${n}:** `)
    // the table of contents and other macros without text of their own: gone, their parameters too
    .replace(/<ac:parameter\b[\s\S]*?<\/ac:parameter>/gi, "")
    // links: to a page by its title, to an attachment, to a user, or plain
    .replace(/<ac:link\b[^>]*>([\s\S]*?)<\/ac:link>/gi, (_, inner) => {
      const label = inner.match(/<ac:(?:plain-text-)?link-body>([\s\S]*?)<\/ac:(?:plain-text-)?link-body>/i)?.[1]?.replace(/<[^>]+>/g, "");
      const target = inner.match(/<ri:(page|attachment|user|space)\b[^>]*>/i);
      if (!target) return label ?? "";
      const what = target[1].toLowerCase(), tag = target[0];
      const name = what === "page" ? attr(tag, "ri:content-title") : what === "attachment" ? attr(tag, "ri:filename")
        : what === "space" ? attr(tag, "ri:space-key") : attr(tag, "ri:username") || attr(tag, "ri:userkey") || attr(tag, "ri:account-id");
      return what === "user" ? `@${label || name}` : `[${label || name}${label && label !== name ? ` → ${name}` : ""}]`;
    })
    .replace(/<ac:image\b[\s\S]*?<\/ac:image>/gi, (m) => `[image ${attr(m, "ri:filename") || attr(m, "ri:value")}]`)
    .replace(/<ac:emoticon\b[^>]*\/>/gi, "")
    .replace(/<a\b[^>]*href="([^"]*)"[^>]*>([\s\S]*?)<\/a>/gi, (_, href, text) => {
      const t = text.replace(/<[^>]+>/g, "").trim();
      return t && t !== href ? `[${t}](${href})` : href;
    })
    .replace(/<h([1-6])\b[^>]*>/gi, (_, n) => `\n\n${"#".repeat(Number(n))} `)
    .replace(/<\/h[1-6]>/gi, "\n\n")
    .replace(/<li\b[^>]*>/gi, "\n- ")
    .replace(/<(strong|b)\b[^>]*>([\s\S]*?)<\/\1>/gi, "**$2**")
    .replace(/<code\b[^>]*>([\s\S]*?)<\/code>/gi, "`$1`")
    .replace(/<tr\b[^>]*>/gi, "\n|").replace(/<\/t[hd]>/gi, " |").replace(/<t[hd]\b[^>]*>/gi, " ")
    .replace(/<br\s*\/?>/gi, "\n")
    .replace(/<\/(p|div|table|ul|ol|blockquote|ac:rich-text-body)>/gi, "\n")
    .replace(/<task-status>([^<]*)<\/task-status>/gi, (_, st) => (st === "complete" ? "[x] " : "[ ] "))
    .replace(/<[^>]+>/g, "");
  s = entities(s)
    .replace(/[ \t]+\n/g, "\n").replace(/[ \t]{2,}/g, " ")
    .replace(/\n{3,}/g, "\n\n").trim();
  return s.replace(/\u0000(\d+)\u0000/g, (_, i) => code[Number(i)]);
}

const cut = (s: string, n: number) => (s.length > n ? `${s.slice(0, n)}\n… [cut, ${s.length} chars]` : s);

/** One page as text: where it is, its path in the space, its children, then its content. */
export function formatPage(page: any, baseUrl: string): string {
  const out = [`# ${page.title ?? "(untitled)"}`];
  const meta = [
    ["Space", page.space ? `${page.space.name ?? ""} (${page.space.key ?? ""})` : ""],
    ["Id", page.id], ["Version", page.version?.number],
    ["Updated", `${String(page.version?.when ?? "").slice(0, 10)}${page.version?.by?.displayName ? ` by ${page.version.by.displayName}` : ""}`],
  ].filter(([, v]) => v && String(v).trim()).map(([k, v]) => `${k}: ${v}`);
  out.push(meta.join(" | "));
  const link = page._links?.webui;
  if (link) out.push(`URL: ${webBase(baseUrl)}${link}`);
  if (page.ancestors?.length) out.push(`Path: ${page.ancestors.map((a: any) => a.title).join(" › ")} › ${page.title}`);
  const children = page.children?.page?.results ?? [];
  if (children.length) out.push(`Child pages: ${children.map((c: any) => `${c.title} (${c.id})`).join(", ")}`);
  out.push("", cut(storageToText(page.body?.storage?.value ?? "") || "(empty page)", PAGE_CHARS));
  return out.join("\n");
}

/** Search results, one line each, with the id confluence_page reads. */
export function formatResults(result: any, baseUrl: string, cql: string): string {
  const items = result?.results ?? [];
  if (!items.length) return `No Confluence pages found for: ${cql}`;
  const total = result.totalSize ?? result.size ?? items.length;
  const lines = items.map((p: any) => `- ${p.title} | id ${p.id} | space ${p.space?.key ?? "?"}` +
    `${p.version?.when ? ` | updated ${String(p.version.when).slice(0, 10)}` : ""}` +
    `${p._links?.webui ? ` | ${webBase(baseUrl)}${p._links.webui}` : ""}`);
  return [`Confluence: ${items.length}${total > items.length ? ` of ${total}` : ""} result(s) for: ${cql}`, ...lines].join("\n");
}

/** Why a request failed, in words the model can act on. */
export function failure(status: number, body: string, what: string, host = "Confluence's host"): string {
  if (/egress policy:/.test(body)) return `the sandbox's proxy refused it: ${body.trim()}`;
  const away = unreachable(status, body, "Confluence", host);
  if (away) return away;
  if (status === 401) return "Confluence didn't accept the token: check extensions.confluence_token (pibox init --ask, then pibox setup, pibox up)";
  if (status === 403) return `the token may not read ${what}`;
  if (status === 404) return `${what} doesn't exist, or the token may not see it`;
  if (status === 400) return `Confluence refused the query (${what}): ${body.trim().slice(0, 300)}`;
  return `HTTP ${status}: ${body.trim().slice(0, 300)}`;
}

// ------------------------------------------------------------------ writing (extensions.confluence_write_parents)

/** The pages the agent may write below, from PI_CONFLUENCE_WRITE_PARENTS ("123,456"). */
export const writeParents = (env: string | undefined) => (env ?? "").split(/[,\s]+/).filter((p) => /^\d+$/.test(p));

/** The allowed page a page is below (or is, with itself), or null: the proxy checks the same. */
export function allowedRoot(page: any, parents: string[], itself: boolean): string | null {
  const chain = [...(page?.ancestors ?? []).map((a: any) => String(a.id)), ...(itself ? [String(page?.id)] : [])];
  return [...chain].reverse().find((id) => parents.includes(id)) ?? null;
}

const esc = (s: string) => s.replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");
const escAttr = (s: string) => esc(s).replace(/"/g, "&quot;");

/** Inline Markdown: `code`, **bold**, *italic*, [text](url). */
export function inlineToStorage(text: string): string {
  return text.split(/(`[^`]+`)/).map((part) => {
    if (/^`[^`]+`$/.test(part)) return `<code>${esc(part.slice(1, -1))}</code>`;
    return esc(part)
      .replace(/\[([^\]]+)\]\(([^)\s]+)\)/g, (_, t, href) => `<a href="${escAttr(href.replace(/&amp;/g, "&"))}">${t}</a>`)
      .replace(/\*\*([^*]+)\*\*|__([^_]+)__/g, (_, a, b) => `<strong>${a ?? b}</strong>`)
      .replace(/(^|[^*\w])\*([^*\s][^*]*?)\*(?!\*)/g, "$1<em>$2</em>")
      .replace(/(^|[^_\w])_([^_\s][^_]*?)_(?![_\w])/g, "$1<em>$2</em>");
  }).join("");
}

/** The table of contents macro, from a line "[TOC]" or "[TOC maxLevel=3 minLevel=2]" (Confluence's
 *  own parameters: maxLevel, minLevel, type list|flat, outline, style, exclude, include,
 *  printable, absoluteUrl, separator, class). */
const TOC = /^\s*\[TOC((?:\s+[A-Za-z]+=(?:"[^"]*"|\S+))*)\s*\]\s*$/i;
const TOC_PARAMS = ["maxLevel", "minLevel", "type", "outline", "style", "exclude", "include", "printable", "absoluteUrl", "separator", "class"];

export function tocMacro(params = ""): string {
  const out: string[] = [];
  for (const m of params.matchAll(/([A-Za-z]+)=(?:"([^"]*)"|(\S+))/g)) {
    const name = TOC_PARAMS.find((p) => p.toLowerCase() === m[1].toLowerCase());
    if (name) out.push(`<ac:parameter ac:name="${name}">${esc(m[2] ?? m[3])}</ac:parameter>`);
  }
  return `<ac:structured-macro ac:name="toc" ac:schema-version="1">${out.join("")}</ac:structured-macro>`;
}

const cdata = (s: string) => `<![CDATA[${s.replace(/]]>/g, "]]]]><![CDATA[>")}]]>`;
const ITEM = /^(\s*)([-*+]|\d+[.)])\s+(.*)$/;
const cells = (row: string) => row.trim().replace(/^\|/, "").replace(/\|$/, "").split("|").map((c) => c.trim());

/** Markdown as Confluence's storage format: headings, paragraphs, lists (nested), code blocks (the
 *  code macro), tables, quotes, rules, and the inline forms above. */
export function markdownToStorage(md: string): string {
  const lines = md.replace(/\r\n?/g, "\n").split("\n");
  const out: string[] = [];
  let i = 0;
  while (i < lines.length) {
    const line = lines[i];
    const fence = line.match(/^\s*(```+|~~~+)\s*([\w+#.-]*)\s*$/);
    if (fence) {
      const body: string[] = [];
      for (i++; i < lines.length && !lines[i].trim().startsWith(fence[1]); i++) body.push(lines[i]);
      i++;
      out.push(`<ac:structured-macro ac:name="code">${fence[2] ? `<ac:parameter ac:name="language">${esc(fence[2])}</ac:parameter>` : ""}` +
        `<ac:plain-text-body>${cdata(body.join("\n"))}</ac:plain-text-body></ac:structured-macro>`);
      continue;
    }
    if (!line.trim()) { i++; continue; }
    const toc = line.match(TOC);
    if (toc) { out.push(tocMacro(toc[1])); i++; continue; }
    const heading = line.match(/^(#{1,6})\s+(.*?)\s*#*\s*$/);
    if (heading) { out.push(`<h${heading[1].length}>${inlineToStorage(heading[2])}</h${heading[1].length}>`); i++; continue; }
    if (/^\s*([-*_])(\s*\1){2,}\s*$/.test(line)) { out.push("<hr />"); i++; continue; }
    if (line.trim().startsWith("|") && /^\s*\|?\s*:?-{2,}/.test(lines[i + 1] ?? "")) {
      const head = cells(line);
      const rows: string[][] = [];
      for (i += 2; i < lines.length && lines[i].trim().startsWith("|"); i++) rows.push(cells(lines[i]));
      out.push(`<table><tbody><tr>${head.map((c) => `<th>${inlineToStorage(c)}</th>`).join("")}</tr>` +
        rows.map((r) => `<tr>${r.map((c) => `<td>${inlineToStorage(c)}</td>`).join("")}</tr>`).join("") + "</tbody></table>");
      continue;
    }
    if (/^\s*>/.test(line)) {
      const quote: string[] = [];
      for (; i < lines.length && /^\s*>/.test(lines[i]); i++) quote.push(lines[i].replace(/^\s*>\s?/, ""));
      out.push(`<blockquote>${markdownToStorage(quote.join("\n"))}</blockquote>`);
      continue;
    }
    if (ITEM.test(line)) {
      const stack: { indent: number; tag: string }[] = [];
      let html = "";
      while (i < lines.length) {
        const m = lines[i].match(ITEM);
        if (m) {
          const indent = m[1].replace(/\t/g, "    ").length, tag = /\d/.test(m[2]) ? "ol" : "ul";
          while (stack.length && stack[stack.length - 1].indent > indent) html += `</li></${stack.pop()!.tag}>`;
          const top = stack[stack.length - 1];
          if (top && top.indent === indent && top.tag !== tag) { html += `</li></${stack.pop()!.tag}>`; }
          const same = stack[stack.length - 1];
          if (same && same.indent === indent) html += "</li><li>";
          else { stack.push({ indent, tag }); html += `<${tag}><li>`; }
          html += inlineToStorage(m[3].trim());
          i++;
        } else if (lines[i].trim() && /^\s+/.test(lines[i])) {
          html += " " + inlineToStorage(lines[i].trim()); i++;
        } else if (!lines[i].trim() && ITEM.test(lines[i + 1] ?? "")) {
          i++;
        } else break;
      }
      while (stack.length) html += `</li></${stack.pop()!.tag}>`;
      out.push(html);
      continue;
    }
    const para: string[] = [];
    for (; i < lines.length && lines[i].trim() && !ITEM.test(lines[i]) && !TOC.test(lines[i]) && !/^(#{1,6}\s|\s*```|\s*~~~|\s*>)/.test(lines[i])
      && !(lines[i].trim().startsWith("|") && /^\s*\|?\s*:?-{2,}/.test(lines[i + 1] ?? "")); i++) para.push(lines[i].trim());
    if (!para.length) { para.push(line.trim()); i++; }
    out.push(`<p>${para.map(inlineToStorage).join("<br />")}</p>`);
  }
  return out.join("");
}

/** Whether storage has a table of contents already. */
export const hasToc = (storage: string) => /<ac:structured-macro\b[^>]*ac:name="toc"/i.test(storage);

/** Markdown as storage, with a table of contents at the top when asked and none is in it yet. */
export function withToc(md: string, toc?: boolean): string {
  const storage = markdownToStorage(md);
  return toc && !hasToc(storage) ? `${tocMacro()}${storage}` : storage;
}

/** The body of POST /rest/api/content: a new page below parentId. The proxy sets the space itself. */
export const createBody = (parentId: string, title: string, storage: string) => ({
  type: "page", title, ancestors: [{ id: parentId }], body: { storage: { value: storage, representation: "storage" } },
});

/** The body of PUT /rest/api/content/<id>: the page's next version. */
export const updateBody = (page: any, title: string, storage: string, message?: string) => ({
  id: String(page.id), type: "page", title,
  version: { number: Number(page.version?.number ?? 0) + 1, ...(message ? { message } : {}) },
  body: { storage: { value: storage, representation: "storage" } },
});
