// node --experimental-strip-types --test sandbox/test/*.test.ts
import { test } from "node:test";
import assert from "node:assert/strict";
import {
  apiUrl, failure, formatPage, formatResults, pagePath, pageRef, searchCql, searchPath, storageToText,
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
  assert.match(text, /\[Other Page\] and \[site\]\(https:\/\/x\.example\)/);
  assert.ok(!text.includes("maxLevel") && !text.includes("2\n"), text);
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
