// node --experimental-strip-types --test sandbox/test/*.test.ts
// Every extension Pi loads must at least parse: the other tests import only the libraries (lib/),
// so a syntax error in an extension itself would show up only when Pi starts.
import { test } from "node:test";
import assert from "node:assert/strict";
import { readdirSync, readFileSync } from "node:fs";
import { stripTypeScriptTypes } from "node:module";
import { join } from "node:path";

const dir = join(import.meta.dirname, "..", "extensions");
const files = [...readdirSync(dir).filter((f) => f.endsWith(".ts")).map((f) => join(dir, f)),
  ...readdirSync(join(dir, "lib")).filter((f) => f.endsWith(".ts")).map((f) => join(dir, "lib", f))];

test("every extension parses", () => {
  assert.ok(files.some((f) => f.endsWith("confluence.ts")), "found no extensions");
  for (const file of files) {
    // the parser Node itself uses for .ts: it throws on a syntax error, as Pi's loader would
    assert.doesNotThrow(() => stripTypeScriptTypes(readFileSync(file, "utf8"), { mode: "strip" }), file);
  }
});
