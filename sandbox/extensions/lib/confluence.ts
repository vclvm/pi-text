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

const CONTAINER_TEXT: Record<string, string> = {
  expand: "expand", info: "info", note: "note", tip: "tip", warning: "warning", panel: "panel", section: "columns", column: "column",
};

/** Macro parameters as words: ` maxLevel=2 exclude="^A b$"`. */
const paramWords = (params: [string, string][]) => params.map(([k, v]) =>
  ` ${k}=${/[\s"\]}]/.test(v) || !v ? `"${v.replace(/"/g, "")}"` : v}`).join("");

/** One macro (its inner macros already text) in the notation the write tools take, so a page read
 *  and written back keeps it: [TOC …], [CHILDREN …], {status:green|Done}, ":::expand Title" … ":::".
 *  Other macros: their body, if they have one. */
function macroText(name: string, inner: string, keep: (t: string) => string): string {
  const params: [string, string][] = [...inner.matchAll(/<ac:parameter\b[^>]*ac:name="([^"]*)"[^>]*>([\s\S]*?)<\/ac:parameter>/gi)]
    .map(([, k, v]) => [k, entities(v.replace(/<[^>]+>/g, ""))]);
  const get = (k: string) => params.find(([n]) => n.toLowerCase() === k)?.[1] ?? "";
  const body = inner.match(/<ac:rich-text-body>([\s\S]*)<\/ac:rich-text-body>/i)?.[1];
  if (name === "toc" || name === "children") return `\n${keep(`[${name.toUpperCase()}${paramWords(params)}]`)}\n`;
  if (name === "status") return keep(`{status:${(get("colour") || get("color") || "grey").toLowerCase()}|${get("title")}}`);
  const head = CONTAINER_TEXT[name];
  if (head) {
    const arg = name === "column" ? get("width") : name === "section" ? "" : get("title");
    return `\n\n${keep(`:::${head}${arg ? ` ${arg}` : ""}`)}\n\n${body ?? ""}\n\n${keep(":::")}\n\n`;
  }
  return body ?? "";
}

/** The storage format as text: headings, lists, tables, code and links kept readable, macros in the
 *  write tools' notation. */
export function storageToText(xml: string): string {
  const code: string[] = [];
  const keep = (text: string) => `\u0000${code.push(text) - 1}\u0000`;   // code stays as it is written
  let s = xml
    .replace(/<ac:structured-macro\b([^>]*?)\s*\/>/gi, "<ac:structured-macro$1></ac:structured-macro>")
    // code and noformat macros: their body as a fenced block, with the code macro's title and options
    .replace(/<ac:structured-macro\b[^>]*ac:name="(code|noformat)"[^>]*>([\s\S]*?)<\/ac:structured-macro>/gi, (_, _n, inner) => {
      const param = (k: string) => inner.match(new RegExp(`<ac:parameter\\b[^>]*ac:name="${k}"[^>]*>([^<]*)<\\/ac:parameter>`, "i"))?.[1] ?? "";
      const options = paramWords(CODE_PARAMS.filter((k) => k !== "language" && param(k)).map((k) => [k, entities(param(k))]))
        .replace(/ (linenumbers|collapse)=true\b/g, " $1");
      const body = inner.match(/<ac:plain-text-body>\s*<!\[CDATA\[([\s\S]*?)\]\]>\s*<\/ac:plain-text-body>/i)?.[1] ?? "";
      return `\n${keep(`\`\`\`${param("language")}${options}\n${body.replace(/\n+$/, "")}\n\`\`\``)}\n`;
    });
  // every other macro, innermost first
  const innermost = /<ac:structured-macro\b([^>]*)>((?:(?!<ac:structured-macro\b)[\s\S])*?)<\/ac:structured-macro>/gi;
  for (let before = ""; before !== s;) {
    before = s;
    s = s.replace(innermost, (_, attrs, inner) => macroText(attr(attrs, "ac:name").toLowerCase(), inner, keep));
  }
  s = s
    .replace(/<!\[CDATA\[([\s\S]*?)\]\]>/g, (_, t) => t.replace(/&/g, "&amp;").replace(/</g, "&lt;"))
    .replace(/<ac:parameter\b[\s\S]*?<\/ac:parameter>/gi, "")
    .replace(/<ac:link\b[^>]*>([\s\S]*?)<\/ac:link>/gi, (_, inner) => {
      const label = inner.match(/<ac:(?:plain-text-)?link-body>([\s\S]*?)<\/ac:(?:plain-text-)?link-body>/i)?.[1]?.replace(/<[^>]+>/g, "");
      const target = inner.match(/<ri:(page|attachment|user|space)\b[^>]*>/i);
      if (!target) return label ?? "";
      const what = target[1].toLowerCase(), tag = target[0];
      const name = what === "page" ? attr(tag, "ri:content-title") : what === "attachment" ? attr(tag, "ri:filename")
        : what === "space" ? attr(tag, "ri:space-key") : attr(tag, "ri:username") || attr(tag, "ri:userkey") || attr(tag, "ri:account-id");
      if (what === "user") return `@${label || name}`;
      if (what === "page") {
        const space = attr(tag, "ri:space-key");
        return `[[${space ? `${space}:` : ""}${name}${label && label !== name ? `|${label}` : ""}]]`;
      }
      return `[${label || name}${label && label !== name ? ` → ${name}` : ""}]`;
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
    .replace(/<ac:task-id>[^<]*<\/ac:task-id>/gi, "").replace(/<ac:task>/gi, "\n- ")
    .replace(/<(strong|b)\b[^>]*>([\s\S]*?)<\/\1>/gi, "**$2**")
    .replace(/<code\b[^>]*>([\s\S]*?)<\/code>/gi, "`$1`")
    .replace(/<tr\b[^>]*>/gi, "\n|").replace(/<\/t[hd]>/gi, " |").replace(/<t[hd]\b[^>]*>/gi, " ")
    .replace(/<br\s*\/?>/gi, "\n")
    .replace(/<\/(p|div|table|ul|ol|blockquote|ac:rich-text-body|ac:task-list)>/gi, "\n")
    .replace(/<(?:ac:)?task-status>([^<]*)<\/(?:ac:)?task-status>/gi, (_, st) => (st === "complete" ? "[x] " : "[ ] "))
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

/** A macro of the storage format, with its parameters and, for one that holds text, its body. */
export function macro(name: string, params: [string, string][] = [], body?: string): string {
  return `<ac:structured-macro ac:name="${name}" ac:schema-version="1">` +
    params.map(([k, v]) => `<ac:parameter ac:name="${k}">${esc(v)}</ac:parameter>`).join("") +
    `${body === undefined ? "" : `<ac:rich-text-body>${body}</ac:rich-text-body>`}</ac:structured-macro>`;
}

/** Parameters from words: key=value, key="a value", or a bare key (true); only the macro's own, by
 *  their names in any case. */
function params(text: string, known: string[]): [string, string][] {
  const out: [string, string][] = [];
  for (const m of text.matchAll(/([A-Za-z]+)(?:=(?:"([^"]*)"|(\S+)))?/g)) {
    const name = known.find((k) => k.toLowerCase() === m[1].toLowerCase());
    if (name) out.push([name, m[2] ?? m[3] ?? "true"]);
  }
  return out;
}

const COLOURS: Record<string, string> = { grey: "Grey", gray: "Grey", red: "Red", yellow: "Yellow", green: "Green", blue: "Blue", purple: "Purple" };

/** A status label: {status:green|Done}. */
export const statusMacro = (title: string, colour = "grey") =>
  macro("status", [["colour", COLOURS[colour.toLowerCase()] ?? "Grey"], ["title", title.trim()]]);

/** A link to a page by its title: [[Title]], [[SPACE:Title]], [[Title|the link's text]]. */
export function pageLink(target: string, label?: string): string {
  const m = target.trim().match(/^([A-Z0-9~_-]+):(.+)$/);
  const space = m ? m[1] : "", title = (m ? m[2] : target).trim();
  return `<ac:link><ri:page ${space ? `ri:space-key="${escAttr(space)}" ` : ""}ri:content-title="${escAttr(title)}" />` +
    `${label?.trim() ? `<ac:plain-text-link-body>${cdata(label.trim())}</ac:plain-text-link-body>` : ""}</ac:link>`;
}

/** Inline Markdown: `code`, **bold**, *italic*, [text](url), [[Page]], {status:colour|Text}. */
export function inlineToStorage(text: string): string {
  const held: string[] = [];
  const hold = (xml: string) => `\u0001${held.push(xml) - 1}\u0001`;   // finished markup: no emphasis inside
  const s = esc(text
    .replace(/`([^`]+)`/g, (_, c) => hold(`<code>${esc(c)}</code>`))
    .replace(/\{status(?::([A-Za-z]+))?\|([^}|]+)\}/g, (_, c, t) => hold(statusMacro(t, c)))
    .replace(/\[\[([^\]|]+)(?:\|([^\]]+))?\]\]/g, (_, target, label) => hold(pageLink(target, label))))
    .replace(/\[([^\]]+)\]\(([^)\s]+)\)/g, (_, t, href) => `${hold(`<a href="${escAttr(href.replace(/&amp;/g, "&"))}">`)}${t}${hold("</a>")}`)
    .replace(/\*\*([^*]+)\*\*|__([^_]+)__/g, (_, a, b) => `<strong>${a ?? b}</strong>`)
    .replace(/(^|[^*\w])\*([^*\s][^*]*?)\*(?!\*)/g, "$1<em>$2</em>")
    .replace(/(^|[^_\w])_([^_\s][^_]*?)_(?![_\w])/g, "$1<em>$2</em>");
  return s.replace(/\u0001(\d+)\u0001/g, (_, n) => held[Number(n)]);
}

/** The table of contents macro, from a line "[TOC]" or "[TOC maxLevel=3 minLevel=2]" (Confluence's
 *  own parameters: maxLevel, minLevel, type list|flat, outline, style, exclude, include,
 *  printable, absoluteUrl, separator, class). */
const TOC = /^\s*\[TOC((?:\s+[A-Za-z]+(?:=(?:"[^"]*"|\S+))?)*)\s*\]\s*$/i;
const TOC_PARAMS = ["maxLevel", "minLevel", "type", "outline", "style", "exclude", "include", "printable", "absoluteUrl", "separator", "class"];
export const tocMacro = (text = "") => macro("toc", params(text, TOC_PARAMS));

/** The child pages, from a line "[CHILDREN]" or "[CHILDREN depth=2 sort=title]". */
const CHILDREN = /^\s*\[CHILDREN((?:\s+[A-Za-z]+(?:=(?:"[^"]*"|\S+))?)*)\s*\]\s*$/i;
const CHILDREN_PARAMS = ["depth", "all", "sort", "reverse", "style", "first", "excerptType"];
export const childrenMacro = (text = "") => macro("children", params(text, CHILDREN_PARAMS));

/** The code macro's options after the language: ```java title="Example" linenumbers collapse */
const CODE_PARAMS = ["language", "title", "linenumbers", "collapse", "firstline", "theme"];

/** Blocks with Markdown inside: a line ":::name argument" opens one, a line ":::" closes it; they nest. */
const OPEN = /^\s*:::\s*([A-Za-z]+)\s*(.*?)\s*$/;
const CLOSE = /^\s*:::\s*$/;
const CONTAINERS = ["expand", "info", "note", "tip", "warning", "panel", "columns", "column"];

function container(kind: string, arg: string, inner: string): string {
  if (kind === "columns") return macro("section", [], inner);
  if (kind === "column") return macro("column", arg ? [["width", arg]] : [], inner);
  return macro(kind, arg ? [["title", arg]] : [], inner);
}

/** The lines up to the ":::" that closes the block opened before `start` (inner blocks and code
 *  fences kept whole), and where the text goes on. */
function blockBody(lines: string[], start: number): [string[], number] {
  const body: string[] = [];
  let depth = 1, fence = "", i = start;
  for (; i < lines.length; i++) {
    const l = lines[i], f = l.match(/^\s*(```+|~~~+)/);
    if (fence) { if (f && l.trim().startsWith(fence)) fence = ""; }
    else if (f) fence = f[1];
    else if (OPEN.test(l) && CONTAINERS.includes(l.match(OPEN)![1].toLowerCase())) depth++;
    else if (CLOSE.test(l) && --depth === 0) return [body, i + 1];
    body.push(l);
  }
  return [body, i];                                      // never closed: to the end
}

const cdata = (s: string) => `<![CDATA[${s.replace(/]]>/g, "]]]]><![CDATA[>")}]]>`;
const ITEM = /^(\s*)([-*+]|\d+[.)])\s+(.*)$/;
const TASK = /^\s*[-*+]\s+\[([ xX])\]\s+(.*)$/;
const cells = (row: string) => row.trim().replace(/^\|/, "").replace(/\|$/, "").split("|").map((c) => c.trim());
const tableStart = (line: string, next = "") => line.trim().startsWith("|") && /^\s*\|?\s*:?-{2,}/.test(next);
const opens = (line: string) => CONTAINERS.includes(line.match(OPEN)?.[1].toLowerCase() ?? "");
const blockStart = (line: string, next?: string) => ITEM.test(line) || TOC.test(line) || CHILDREN.test(line) ||
  opens(line) || CLOSE.test(line) || /^(#{1,6}\s|\s*```|\s*~~~|\s*>)/.test(line) || tableStart(line, next);

/** Markdown as Confluence's storage format: headings, paragraphs, lists (nested), task lists, code
 *  blocks (the code macro), tables, quotes, rules, the inline forms above, and the macros: blocks
 *  (:::expand, :::info …, :::columns), [TOC], [CHILDREN]. */
export function markdownToStorage(md: string): string {
  const lines = md.replace(/\r\n?/g, "\n").split("\n");
  const out: string[] = [];
  let i = 0;
  while (i < lines.length) {
    const line = lines[i];
    const open = line.match(OPEN);
    if (open && CONTAINERS.includes(open[1].toLowerCase())) {
      const [body, next] = blockBody(lines, i + 1);
      out.push(container(open[1].toLowerCase(), open[2], markdownToStorage(body.join("\n"))));
      i = next;
      continue;
    }
    const fence = line.match(/^\s*(```+|~~~+)\s*([\w+#.-]*)\s*(.*?)\s*$/);
    if (fence) {
      const body: string[] = [];
      for (i++; i < lines.length && !lines[i].trim().startsWith(fence[1]); i++) body.push(lines[i]);
      i++;
      if (fence[2].toLowerCase() === "expand") {        // ```expand: its first line the title, then Markdown
        const title = fence[3] || (body.shift() ?? "").trim();
        out.push(container("expand", title, markdownToStorage(body.join("\n"))));
        continue;
      }
      const options = params(fence[3], CODE_PARAMS.filter((k) => k !== "language"));
      out.push(`<ac:structured-macro ac:name="code">${fence[2] ? `<ac:parameter ac:name="language">${esc(fence[2])}</ac:parameter>` : ""}` +
        options.map(([k, v]) => `<ac:parameter ac:name="${k}">${esc(v)}</ac:parameter>`).join("") +
        `<ac:plain-text-body>${cdata(body.join("\n"))}</ac:plain-text-body></ac:structured-macro>`);
      continue;
    }
    if (!line.trim() || CLOSE.test(line)) { i++; continue; }   // a ":::" that closes nothing: dropped
    const toc = line.match(TOC);
    if (toc) { out.push(tocMacro(toc[1])); i++; continue; }
    const children = line.match(CHILDREN);
    if (children) { out.push(childrenMacro(children[1])); i++; continue; }
    const heading = line.match(/^(#{1,6})\s+(.*?)\s*#*\s*$/);
    if (heading) { out.push(`<h${heading[1].length}>${inlineToStorage(heading[2])}</h${heading[1].length}>`); i++; continue; }
    if (/^\s*([-*_])(\s*\1){2,}\s*$/.test(line)) { out.push("<hr />"); i++; continue; }
    if (tableStart(line, lines[i + 1])) {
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
    if (TASK.test(line)) {
      const tasks: string[] = [];
      for (let m; i < lines.length && (m = lines[i].match(TASK)); i++) {
        tasks.push(`<ac:task><ac:task-status>${m[1] === " " ? "incomplete" : "complete"}</ac:task-status>` +
          `<ac:task-body>${inlineToStorage(m[2].trim())}</ac:task-body></ac:task>`);
      }
      out.push(`<ac:task-list>${tasks.join("")}</ac:task-list>`);
      continue;
    }
    if (ITEM.test(line)) {
      const stack: { indent: number; tag: string }[] = [];
      let html = "";
      while (i < lines.length) {
        const m = lines[i].match(ITEM);
        if (m && !(stack.length === 0 && TASK.test(lines[i]))) {
          const indent = m[1].replace(/\t/g, "    ").length, tag = /\d/.test(m[2]) ? "ol" : "ul";
          while (stack.length && stack[stack.length - 1].indent > indent) html += `</li></${stack.pop()!.tag}>`;
          const top = stack[stack.length - 1];
          if (top && top.indent === indent && top.tag !== tag) { html += `</li></${stack.pop()!.tag}>`; }
          const same = stack[stack.length - 1];
          if (same && same.indent === indent) html += "</li><li>";
          else { stack.push({ indent, tag }); html += `<${tag}><li>`; }
          html += inlineToStorage(m[3].trim());
          i++;
        } else if (lines[i].trim() && /^\s+/.test(lines[i]) && !OPEN.test(lines[i]) && !CLOSE.test(lines[i])) {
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
    for (; i < lines.length && lines[i].trim() && !blockStart(lines[i], lines[i + 1]); i++) para.push(lines[i].trim());
    if (!para.length) { para.push(line.trim()); i++; }
    out.push(`<p>${para.map(inlineToStorage).join("<br />")}</p>`);
  }
  return out.join("");
}

/** What the write tools take, for their descriptions. */
export const WRITE_FORMAT =
  "Content is Markdown: headings, lists, tables, links, quotes; code blocks with options (```java title=\"Example\" " +
  "linenumbers collapse); task lists (- [ ] to do, - [x] done); links to pages [[Page title]], [[SPACE:Title|text]]; " +
  "status labels {status:green|DONE} (grey, red, yellow, green, blue, purple). Confluence macros, each a block from a " +
  "line ':::name …' to a line ':::' with Markdown inside (they nest): ':::expand Title' collapsible, ':::info Title', " +
  "':::note', ':::tip', ':::warning' (panels; the title optional), ':::panel Title', ':::columns' holding " +
  "':::column 50%' blocks side by side. Lines of their own: [TOC] a table of contents (maxLevel=3 minLevel=2 " +
  "type=flat outline exclude=…), [CHILDREN] the list of child pages (depth=2 sort=title). Headings inside an " +
  "expand still appear in the TOC: keep the page's own structure outside expands.";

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
