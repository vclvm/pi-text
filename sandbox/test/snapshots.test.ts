// node --experimental-strip-types --test sandbox/test/*.test.ts
import { test } from "node:test";
import assert from "node:assert/strict";
import { execFileSync } from "node:child_process";
import { existsSync, mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { changes, lastBefore, patch, repositories, restore, snapshot, snapshots, taskStart } from "../extensions/lib/snapshots.ts";
import { checkCommands, failureMessage, modulesOf, runCheck } from "../extensions/lib/check.ts";

const git = (cwd: string, ...a: string[]) =>
  execFileSync("git", ["-c", "user.name=t", "-c", "user.email=t@t", ...a], { cwd, encoding: "utf8" });
const put = (path: string, text: string) => { mkdirSync(join(path, ".."), { recursive: true }); writeFileSync(path, text); };

/** A folder of all services (no repository itself) with two service repositories inside. */
function project() {
  const base = mkdtempSync(join(tmpdir(), "snap-"));
  const root = join(base, "AllServices"), notes = join(base, "notes");
  for (const svc of ["svc-a", "be/svc-b"]) {
    const dir = join(root, svc);
    mkdirSync(dir, { recursive: true });
    git(dir, "init", "-q");
    put(join(dir, ".gitignore"), "target/\n");
    put(join(dir, "pom.xml"), "<project/>");
    put(join(dir, "src/App.java"), `class App {} // ${svc}`);
    git(dir, "add", "-A"); git(dir, "commit", "-qm", "init");
  }
  put(join(root, "README.md"), "all services\n");
  return { root, notes };
}

test("the repositories of a folder of services, each one apart", () => {
  const { root } = project();
  assert.deepEqual(repositories(root).sort(), ["", "be/svc-b", "svc-a"]);
});

test("a snapshot sees the files of every repository, its .gitignore counts, the project's .git stays as it was", async () => {
  const { root, notes } = project();
  const headBefore = git(join(root, "svc-a"), "rev-parse", "HEAD");
  const s1 = await snapshot(notes, root, "before: fix it", "initial");
  put(join(root, "svc-a/src/App.java"), "class App { int x; }");
  put(join(root, "be/svc-b/src/New.java"), "class New {}");
  rmSync(join(root, "README.md"));
  put(join(root, "svc-a/target/App.class"), "binary");                      // ignored
  const s2 = await snapshot(notes, root, "now", "initial");
  const list = await changes(notes, root, s1, s2);
  assert.deepEqual(list.map((c) => `${c.status} ${c.path}`), ["A be/svc-b/src/New.java", "D README.md", "M svc-a/src/App.java"]);
  assert.match(await patch(notes, root, s1, s2), /^diff --git a\/svc-a\/src\/App\.java b\/svc-a\/src\/App\.java/m);
  assert.equal(git(join(root, "svc-a"), "rev-parse", "HEAD"), headBefore);  // no commit of ours
  assert.equal(git(join(root, "svc-a"), "stash", "list"), "");
  assert.match(git(join(root, "svc-a"), "status", "--porcelain"), /M src\/App\.java/);   // the change is the user's to commit
  assert.equal(snapshots(notes).length, 2);
});

test("undo puts the files back, removes what was created, and is undone by the next undo", async () => {
  const { root, notes } = project();
  const s1 = await snapshot(notes, root, "before: fix it", "T1");
  put(join(root, "svc-a/src/App.java"), "broken");
  put(join(root, "be/svc-b/src/New.java"), "new");
  rmSync(join(root, "README.md"));
  const now = await snapshot(notes, root, "before: /undo run", "T1");
  assert.equal(lastBefore(notes)?.id, now.id);
  await restore(notes, root, s1, now);
  assert.equal(readFileSync(join(root, "svc-a/src/App.java"), "utf8"), "class App {} // svc-a");
  assert.equal(existsSync(join(root, "be/svc-b/src/New.java")), false);
  assert.equal(readFileSync(join(root, "README.md"), "utf8"), "all services\n");
  const after = await snapshot(notes, root, "before: /undo run", "T1");
  await restore(notes, root, now, after);                                     // /undo again
  assert.equal(readFileSync(join(root, "svc-a/src/App.java"), "utf8"), "broken");
  assert.equal(readFileSync(join(root, "be/svc-b/src/New.java"), "utf8"), "new");
  assert.equal(taskStart(notes, "T1")?.id, s1.id);
});

test("the check: the commands under ## Check, the modules of the changed files, the exit code decides", async () => {
  const rules = "# Project rules\n<!-- hint -->\n## Build\n- mvn verify\n## Check\n<!-- e.g. mvn test -->\n- `mvn -q -pl \"$MODULES\" test`\n```\nnpm test\n```\n## Don't\n- x\n";
  assert.deepEqual(checkCommands(rules), ['mvn -q -pl "$MODULES" test', "npm test"]);
  assert.deepEqual(checkCommands("# Rules\n## Build\nmvn"), []);
  const { root } = project();
  assert.deepEqual(modulesOf(root, ["svc-a/src/App.java", "be/svc-b/src/x/Y.java", "README.md"]), ["be/svc-b", "svc-a"]);
  const ok = await runCheck(['test "$MODULES" = "svc-a"', "echo $CHANGED_FILES"], root, ["svc-a/src/App.java"], 10);
  assert.equal(ok.ok, true);
  assert.equal(ok.output, "svc-a/src/App.java");
  const bad = await runCheck(["echo compiling", "echo 'App.java:3: error' >&2; exit 2", "echo never"], root, [], 10);
  assert.deepEqual([bad.ok, bad.code, bad.command], [false, 2, "echo 'App.java:3: error' >&2; exit 2"]);
  assert.match(failureMessage(bad, 1, 2), /attempt 1 of 2.*exit code 2[\s\S]*App\.java:3: error/);
  const slow = await runCheck(["sleep 5"], root, [], 1);
  assert.equal(slow.ok, false);
  assert.match(slow.output, /stopped after 1 s/);
});
