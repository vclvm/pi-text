// node --experimental-strip-types --test sandbox/test/*.test.ts
import { test } from "node:test";
import assert from "node:assert/strict";
import {
  allowedRoot, apiUrl, childrenMacro, createBody, failure, formatPage, formatResults, hasToc, inlineToStorage, macro,
  markdownToStorage, pageLink, pagePath, pageRef, searchCql, searchPath, statusMacro, storageToText, tocMacro, updateBody,
  withToc, WRITE_FORMAT, writeParents,
} from "../extensions/lib/confluence.ts";

test("the agent asks the proxy over plain http, with the context path kept", () => {
  assert.equal(apiUrl("https://corp.example/wiki/", "/rest/api/content/1"), "http://corp.example/wiki/rest/api/content/1");
  assert.equal(apiUrl("https://wiki.corp:8443", "/r"), "http://wiki.corp:8443/r");
});

test("a page from an id, any form of its URL, or SPACE:Title", () => {
  assert.deepEqual(pageRef("123456"), { id: "123456" });
  assert.deepEqual(pageRef("https://wiki.corp/pages/viewpage.action?pageId=42"), { id: "42" });
  assert.deepEqual(pageRef("https://you.atlassian.net/wiki/spaces/DEV/pages/987/Some+Title"), { id: "987" });
  assert.deepEqual(pageRef("https://wiki.corp/display/DEV/Release+Process"), { space: "DEV", title: "Release Process" });
  assert.deepEqual(pageRef("https://wiki.corp/display/DEV/%D0%9F%D0%BB%D0%B0%D0%BD"), { space: "DEV", title: "План" });
  assert.deepEqual(pageRef("DEV: Release Process"), { space: "DEV", title: "Release Process" });
  assert.equal(pageRef("https://wiki.corp/x/AbCd"), null);
  assert.equal(pageRef("just words"), null);
  assert.equal(pagePath({ space: "DEV", title: "A & B" }),
    "/rest/api/content?type=page&spaceKey=DEV&title=A%20%26%20B&expand=body.storage,space,version,ancestors,children.page");
});

test("search CQL: words in titles and text, a space, or the model's own CQL", () => {
  assert.equal(searchCql('retry "policy"'), 'type = page AND (title ~ "retry \\"policy\\"" OR text ~ "retry \\"policy\\"")');
  assert.equal(searchCql("label = adr", "DEV", true), 'space = "DEV" AND (label = adr)');
  assert.match(searchPath("x", 500), /limit=25&/);
});

test("the storage format becomes readable text", () => {
  const xml = '<h2>Setup</h2><p>Run <code>make</code> &amp; <strong>wait</strong>.</p>' +
    '<ul><li>one</li><li>two</li></ul>' +
    '<ac:structured-macro ac:name="code"><ac:parameter ac:name="language">bash</ac:parameter>' +
    '<ac:plain-text-body><![CDATA[echo "<a>" && ls]]></ac:plain-text-body></ac:structured-macro>' +
    '<table><tbody><tr><th>Key</th><th>Value</th></tr><tr><td>a</td><td>1</td></tr></tbody></table>' +
    '<p><ac:link><ri:page ri:content-title="Other Page" /></ac:link> and <a href="https://x.example">site</a></p>' +
    '<ac:structured-macro ac:name="toc"><ac:parameter ac:name="maxLevel">2</ac:parameter></ac:structured-macro>';
  const text = storageToText(xml);
  assert.match(text, /^## Setup\n\nRun `make` & \*\*wait\*\*\./);
  assert.match(text, /\n- one\n- two/);
  assert.match(text, /```bash\necho "<a>" && ls\n```/);
  assert.match(text, /\| Key \| Value \|\n\| a \| 1 \|/);
  assert.match(text, /\[\[Other Page\]\] and \[site\]\(https:\/\/x\.example\)/);
  assert.ok(!text.includes("2\n"), text);                   // macro parameters aren't text
  assert.ok(text.endsWith("[TOC maxLevel=2]"), text);      // the table of contents is shown as a marker
});

test("a page and search results as text, with links people can open", () => {
  const page = {
    id: "42", title: "Release", space: { key: "DEV", name: "Development" }, version: { number: 7, when: "2026-11-02T10:00:00Z", by: { displayName: "Ann" } },
    ancestors: [{ title: "Home" }, { title: "Processes" }], children: { page: { results: [{ id: "43", title: "Hotfix" }] } },
    _links: { webui: "/display/DEV/Release" }, body: { storage: { value: "<p>Steps.</p>" } },
  };
  const text = formatPage(page, "https://corp.example/wiki/");
  assert.match(text, /^# Release\nSpace: Development \(DEV\) \| Id: 42 \| Version: 7 \| Updated: 2026-11-02 by Ann/);
  assert.match(text, /URL: https:\/\/corp\.example\/wiki\/display\/DEV\/Release/);
  assert.match(text, /Path: Home › Processes › Release\nChild pages: Hotfix \(43\)\n\nSteps\./);
  const results = formatResults({ results: [{ id: "42", title: "Release", space: { key: "DEV" } }], totalSize: 3 }, "https://wiki.corp", "q");
  assert.equal(results, "Confluence: 1 of 3 result(s) for: q\n- Release | id 42 | space DEV");
  assert.match(formatResults({ results: [] }, "https://wiki.corp", "q"), /No Confluence pages/);
  assert.match(failure(401, "", "page 1"), /confluence_token/);
});

test("the proxy's 502 becomes what to do, not an HTML page", () => {
  const page = "<html><head><title>502 Bad Gateway</title></head><body><h1>502 Bad Gateway</h1>" +
    "<p>[Errno -3] Temporary failure in name resolution</p></body></html>";
  const text = failure(502, page, "page 1", "wiki.corp");
  assert.match(text, /^Confluence is unreachable from the sandbox: its name wiki\.corp doesn't resolve inside the sandbox/);
  assert.match(text, /pibox setup.*VPN connected.*pibox up/);
  assert.match(text, /don't try them/);
  assert.doesNotMatch(text, /<html>/);
  assert.match(failure(504, "timed out", "page 1", "wiki.corp"), /didn't answer in time/);
  assert.match(failure(500, "boom", "page 1"), /^HTTP 500/);                 // Confluence's own error stays as it is
});


test("writing: the allowed pages, and whether a page is below them", () => {
  assert.deepEqual(writeParents(" 100, 200 x,"), ["100", "200"]);
  assert.deepEqual(writeParents(undefined), []);
  const deep = { id: "111", ancestors: [{ id: "1" }, { id: "100" }, { id: "110" }] };
  assert.equal(allowedRoot(deep, ["100"], false), "100");
  assert.equal(allowedRoot({ id: "100", ancestors: [{ id: "1" }] }, ["100"], false), null);   // the page itself: not changed
  assert.equal(allowedRoot({ id: "100", ancestors: [{ id: "1" }] }, ["100"], true), "100");   // but a parent of new pages
  assert.equal(allowedRoot({ id: "5", ancestors: [{ id: "1" }] }, ["100"], true), null);
});

test("Markdown becomes the storage format", () => {
  const xml = markdownToStorage([
    "# Title", "", "Text with *em*, **bold**, `a<b>` and [a link](https://x.example?a=1&b=2).", "next line", "",
    "- one", "- two", "  - nested", "- three", "", "1. first", "2. second", "",
    "| A | B |", "|---|---|", "| 1 | 2 |", "", "> quoted", "", "```java", 'if (a < b) x("]]>");', "```", "---", "snake_case_name",
  ].join("\n"));
  assert.match(xml, /^<h1>Title<\/h1><p>Text with <em>em<\/em>, <strong>bold<\/strong>, <code>a&lt;b&gt;<\/code> and /);
  assert.match(xml, /<a href="https:\/\/x\.example\?a=1&amp;b=2">a link<\/a>\.<br \/>next line<\/p>/);
  assert.match(xml, /<ul><li>one<\/li><li>two<ul><li>nested<\/li><\/ul><\/li><li>three<\/li><\/ul><ol><li>first<\/li><li>second<\/li><\/ol>/);
  assert.match(xml, /<table><tbody><tr><th>A<\/th><th>B<\/th><\/tr><tr><td>1<\/td><td>2<\/td><\/tr><\/tbody><\/table>/);
  assert.match(xml, /<blockquote><p>quoted<\/p><\/blockquote>/);
  assert.ok(xml.includes('<ac:parameter ac:name="language">java</ac:parameter><ac:plain-text-body><![CDATA[if (a < b) x("]]]]><![CDATA[>");]]>'), xml);
  assert.match(xml, /<hr \/><p>snake_case_name<\/p>$/);
  assert.equal(storageToText(markdownToStorage("## Plan\n\n- a\n- b")), "## Plan\n\n- a\n- b");   // and back
});

test("the bodies of a new page and of a page's next version", () => {
  assert.deepEqual(createBody("100", "Report", "<p>x</p>"),
    { type: "page", title: "Report", ancestors: [{ id: "100" }], body: { storage: { value: "<p>x</p>", representation: "storage" } } });
  const next = updateBody({ id: 111, version: { number: 3 } }, "T", "<p>y</p>", "fixed");
  assert.deepEqual(next.version, { number: 4, message: "fixed" });
  assert.equal(next.id, "111");
  assert.deepEqual(updateBody({ id: "1", version: { number: 1 } }, "T", "").version, { number: 2 });
});

test("a table of contents: [TOC] where it goes, with Confluence's parameters, or at the top", () => {
  assert.equal(markdownToStorage("[TOC]\n\n# A"),
    '<ac:structured-macro ac:name="toc" ac:schema-version="1"></ac:structured-macro><h1>A</h1>');
  assert.equal(tocMacro(' maxlevel=3 minLevel=2 exclude="^Intro$" bogus=1 style=<x>'),
    '<ac:structured-macro ac:name="toc" ac:schema-version="1"><ac:parameter ac:name="maxLevel">3</ac:parameter>' +
    '<ac:parameter ac:name="minLevel">2</ac:parameter><ac:parameter ac:name="exclude">^Intro$</ac:parameter>' +
    '<ac:parameter ac:name="style">&lt;x&gt;</ac:parameter></ac:structured-macro>');
  assert.match(markdownToStorage("Intro\n[TOC maxLevel=2]\n## B"), /^<p>Intro<\/p><ac:structured-macro ac:name="toc"[^>]*><ac:parameter ac:name="maxLevel">2</);
  assert.equal(markdownToStorage("see `[TOC]` and [TOC] inline"), "<p>see <code>[TOC]</code> and [TOC] inline</p>");   // only a line of its own
  assert.ok(withToc("# A", true).startsWith('<ac:structured-macro ac:name="toc"'));
  assert.equal((withToc("[TOC]\n# A", true).match(/ac:name="toc"/g) ?? []).length, 1);                  // never twice
  assert.ok(!hasToc(withToc("# A")));
  const back = storageToText(markdownToStorage('[TOC maxLevel=2 exclude="^A b$"]\n\n## B'));
  assert.equal(back, '[TOC maxLevel=2 exclude="^A b$"]\n\n## B');                                       // read back
  assert.equal(markdownToStorage(back.split("\n")[0]), tocMacro('maxLevel=2 exclude="^A b$"'));          // and written again
  assert.equal(storageToText('<ac:structured-macro ac:name="toc" />'), "[TOC]");
});

test("blocks: expand, panels, columns, with Markdown inside, nested, code fences kept whole", () => {
  const xml = markdownToStorage([
    "## Steps", "", ":::expand Technical details", "| Field | Table |", "|---|---|", "| a | T_A |", "",
    ":::note Careful", "Inside **note**.", ":::", "", "```sql", ":::", "select 1", "```", ":::", "", "After.",
  ].join("\n"));
  assert.equal(xml,
    "<h2>Steps</h2>" +
    macro("expand", [["title", "Technical details"]],
      "<table><tbody><tr><th>Field</th><th>Table</th></tr><tr><td>a</td><td>T_A</td></tr></tbody></table>" +
      macro("note", [["title", "Careful"]], "<p>Inside <strong>note</strong>.</p>") +
      '<ac:structured-macro ac:name="code"><ac:parameter ac:name="language">sql</ac:parameter><ac:plain-text-body><![CDATA[:::\nselect 1]]></ac:plain-text-body></ac:structured-macro>') +
    "<p>After.</p>");
  assert.equal(markdownToStorage(":::info\nNo title.\n:::"), macro("info", [], "<p>No title.</p>"));
  assert.equal(markdownToStorage(":::columns\n:::column 60%\nLeft\n:::\n:::column\nRight\n:::\n:::"),
    macro("section", [], macro("column", [["width", "60%"]], "<p>Left</p>") + macro("column", [], "<p>Right</p>")));
  assert.equal(markdownToStorage(":::expand Open\nnever closed"), macro("expand", [["title", "Open"]], "<p>never closed</p>"));
  assert.equal(markdownToStorage(":::unknown x\ntext"), "<p>:::unknown x<br />text</p>");      // not a macro: text
  assert.equal(markdownToStorage("```expand\nDetails\n- a\n```"), macro("expand", [["title", "Details"]], "<ul><li>a</li></ul>"));
});

test("inline: status labels, links to pages, no emphasis inside finished markup", () => {
  assert.equal(inlineToStorage("State {status:green|Done} and {status|new}"),
    `State ${statusMacro("Done", "green")} and ${statusMacro("new")}`);
  assert.match(statusMacro("x", "Purple"), /<ac:parameter ac:name="colour">Purple<\/ac:parameter><ac:parameter ac:name="title">x</);
  assert.equal(pageLink("DEV:Release_notes_2026", "the notes"),
    '<ac:link><ri:page ri:space-key="DEV" ri:content-title="Release_notes_2026" /><ac:plain-text-link-body><![CDATA[the notes]]></ac:plain-text-link-body></ac:link>');
  assert.equal(inlineToStorage("see [[my_page_name]] and [a](https://x/a_b_c)"),
    `see ${pageLink("my_page_name")} and <a href="https://x/a_b_c">a</a>`);
  assert.equal(inlineToStorage("`{status:red|x}` stays code"), "<code>{status:red|x}</code> stays code");
});

test("task lists, [CHILDREN], code options", () => {
  assert.equal(markdownToStorage("- [ ] write\n- [x] read"),
    "<ac:task-list><ac:task><ac:task-status>incomplete</ac:task-status><ac:task-body>write</ac:task-body></ac:task>" +
    "<ac:task><ac:task-status>complete</ac:task-status><ac:task-body>read</ac:task-body></ac:task></ac:task-list>");
  assert.equal(markdownToStorage("[CHILDREN depth=2 sort=title bogus=1]"), childrenMacro("depth=2 sort=title"));
  assert.match(childrenMacro("all"), /<ac:parameter ac:name="all">true</);
  assert.equal(markdownToStorage('```java title="Example A" linenumbers collapse\nx\n```'),
    '<ac:structured-macro ac:name="code"><ac:parameter ac:name="language">java</ac:parameter>' +
    '<ac:parameter ac:name="title">Example A</ac:parameter><ac:parameter ac:name="linenumbers">true</ac:parameter>' +
    '<ac:parameter ac:name="collapse">true</ac:parameter><ac:plain-text-body><![CDATA[x]]></ac:plain-text-body></ac:structured-macro>');
});

test("what is written reads back the same way, so rewriting a page keeps its macros", () => {
  const md = [
    "[TOC maxLevel=2]", "", "## Create MO", "", "Status: {status:yellow|In review}, see [[DEV:Deliver Vehicle|delivery]].", "",
    ":::expand Technical details", "", ":::info Persistence", "", "Journalled in **_JN** tables.", "", ":::", "",
    "- [ ] check codes", "- [x] map fields", "", "```java title=Handler linenumbers", "x < y", "```", "", ":::", "",
    ":::columns", "", ":::column 50%", "", "Left", "", ":::", "", ":::", "", "[CHILDREN depth=1]",
  ].join("\n");
  const text = storageToText(markdownToStorage(md));
  assert.equal(text, md);
  assert.equal(markdownToStorage(text), markdownToStorage(md));
  assert.equal(storageToText('<ac:structured-macro ac:name="jira"><ac:parameter ac:name="key">A-1</ac:parameter></ac:structured-macro>x'), "x");
  assert.match(WRITE_FORMAT, /:::expand Title/);
});
