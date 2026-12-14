/**
 * Snapshots of the project's files, for /changes and /undo (changes.ts wires this into Pi; this
 * folder has no index.ts, so Pi doesn't load it as an extension). They live in shadow git
 * repositories in the notes folder (.context/shadow/), never in the project's own .git: no branch,
 * commit, stash or object of yours is touched.
 *
 * A folder of several repositories (one per service) has one shadow repository per repository in it,
 * because git keeps a repository inside another one as a mere link: the parent's shadow leaves the
 * inner ones out. Each repository's .gitignore counts as usual (target/, node_modules/ stay out).
 * .context/state/snapshots.jsonl lists the snapshots: id, time, label, task, commit per repository.
 */
import { execFile } from "node:child_process";
import { appendFileSync, existsSync, mkdirSync, readdirSync, readFileSync, rmSync, statSync, writeFileSync } from "node:fs";
import { dirname, join, relative, sep } from "node:path";
import { promisify } from "node:util";
import { contextDir, stateDir } from "./layout.ts";

const run = promisify(execFile);
const SKIP = new Set(["node_modules", "target", "build", "dist", ".venv", "venv", ".gradle", ".idea", ".mvn", "__pycache__"]);
const DEPTH = 4;                      // how deep repositories are looked for inside the project
const EMPTY_TREE = "4b825dc642cb6eb9a060e54bf8d69288fbee4904";

export interface Snapshot { id: number; at: string; label: string; task: string; commits: Record<string, string> }
export interface Change {
  status: "A" | "M" | "D";
  path: string;                       // relative to the project's root
  repo: string;                       // the repository it belongs to ("" = the root)
}

const shadowRoot = (notes: string) => join(contextDir(notes), "shadow");
const listPath = (notes: string) => join(stateDir(notes), "snapshots.jsonl");
const shadowOf = (notes: string, repo: string) => join(shadowRoot(notes), `${repo ? repo.split(sep).join("__") : "_root"}.git`);

/** The repositories in the project, relative to its root ("" = the root itself, repository or not). */
export function repositories(root: string): string[] {
  const found: string[] = [""];
  const walk = (dir: string, depth: number) => {
    if (depth > DEPTH) return;
    let names: string[] = [];
    try { names = readdirSync(dir); } catch { return; }
    for (const name of names) {
      if (SKIP.has(name) || name === ".git" || name.startsWith(".")) continue;
      const path = join(dir, name);
      try { if (!statSync(path).isDirectory()) continue; } catch { continue; }
      if (existsSync(join(path, ".git"))) found.push(relative(root, path));
      walk(path, depth + 1);
    }
  };
  walk(root, 1);
  return found;
}

/** git on a shadow repository, the project's folder as its work tree; nothing of the user's config
 *  that could stop or slow it (hooks, signing, a pager). */
async function git(notes: string, root: string, repo: string, args: string[]): Promise<string> {
  const { stdout } = await run("git", [
    "-c", "core.hooksPath=/dev/null", "-c", "commit.gpgsign=false", "-c", "core.autocrlf=false",
    "-c", "user.name=pibox", "-c", "user.email=pibox@localhost", "-c", "core.quotepath=false",
    `--git-dir=${shadowOf(notes, repo)}`, `--work-tree=${join(root, repo)}`, ...args,
  ], { cwd: join(root, repo), maxBuffer: 64 * 1024 * 1024, env: { ...process.env, GIT_TERMINAL_PROMPT: "0" } });
  return stdout;
}

async function prepare(notes: string, root: string, repo: string, inner: string[]) {
  const dir = shadowOf(notes, repo);
  if (!existsSync(join(dir, "HEAD"))) {
    mkdirSync(dirname(dir), { recursive: true });
    await run("git", ["init", "-q", "--bare", dir]);
  }
  // the repositories inside this one are snapshot on their own
  const own = inner.filter((r) => r !== repo && (repo === "" || r.startsWith(repo + sep)))
    .map((r) => `/${relative(join(root, repo), join(root, r)).split(sep).join("/")}/`);
  mkdirSync(join(dir, "info"), { recursive: true });
  writeFileSync(join(dir, "info", "exclude"), `${own.join("\n")}\n`);
}

export function snapshots(notes: string): Snapshot[] {
  try {
    return readFileSync(listPath(notes), "utf8").split("\n").filter(Boolean).map((l) => JSON.parse(l));
  } catch {
    return [];
  }
}

/** A snapshot of every repository of the project as it is now. */
export async function snapshot(notes: string, root: string, label: string, task: string): Promise<Snapshot> {
  const repos = repositories(root);
  const commits: Record<string, string> = {};
  for (const repo of repos) {
    await prepare(notes, root, repo, repos);
    await git(notes, root, repo, ["add", "-A", "--ignore-errors", "."]).catch(() => "");   // an unreadable file: the rest
    await git(notes, root, repo, ["commit", "-q", "--allow-empty", "--no-verify", "-m", label]);
    commits[repo] = (await git(notes, root, repo, ["rev-parse", "HEAD"])).trim();
  }
  const list = snapshots(notes);
  const snap: Snapshot = { id: (list.at(-1)?.id ?? 0) + 1, at: new Date().toISOString(), label, task, commits };
  mkdirSync(stateDir(notes), { recursive: true });
  appendFileSync(listPath(notes), `${JSON.stringify(snap)}\n`);
  return snap;
}

/** What changed from one snapshot to another, file by file. */
export async function changes(notes: string, root: string, from: Snapshot, to: Snapshot): Promise<Change[]> {
  const out: Change[] = [];
  for (const [repo, commit] of Object.entries(to.commits)) {
    const base = from.commits[repo] ?? EMPTY_TREE;
    if (base === commit) continue;
    const lines = await git(notes, root, repo, ["diff", "--no-renames", "--name-status", "-z", base, commit]);
    const parts = lines.split("\0").filter(Boolean);
    for (let i = 0; i + 1 < parts.length; i += 2) {
      const status = parts[i][0] as Change["status"];
      out.push({ status, path: repo ? join(repo, parts[i + 1]) : parts[i + 1], repo });
    }
  }
  return out.sort((a, b) => a.path.localeCompare(b.path));
}

/** The diff from one snapshot to another, as a patch (paths relative to the project's root). */
export async function patch(notes: string, root: string, from: Snapshot, to: Snapshot): Promise<string> {
  const out: string[] = [];
  for (const [repo, commit] of Object.entries(to.commits)) {
    const base = from.commits[repo] ?? EMPTY_TREE;
    if (base === commit) continue;
    const prefix = repo ? `${repo.split(sep).join("/")}/` : "";
    out.push(await git(notes, root, repo, ["diff", "--no-renames", `--src-prefix=a/${prefix}`, `--dst-prefix=b/${prefix}`, base, commit]));
  }
  return out.join("");
}

/** Put the files back as they were in `to`: what was created since goes, the rest comes back. Only
 *  what changed between `to` and `now` is touched; take `now` right before, so this is undone too. */
export async function restore(notes: string, root: string, to: Snapshot, now: Snapshot): Promise<Change[]> {
  const changed = await changes(notes, root, to, now);
  for (const repo of Object.keys(now.commits)) {
    const mine = changed.filter((c) => c.repo === repo);
    const back = mine.filter((c) => c.status !== "A").map((c) => (repo ? relative(repo, c.path) : c.path));
    for (const c of mine.filter((c) => c.status === "A")) rmSync(join(root, c.path), { force: true });
    if (back.length && to.commits[repo]) {
      for (let i = 0; i < back.length; i += 200) {
        await git(notes, root, repo, ["checkout", to.commits[repo], "--", ...back.slice(i, i + 200)]);
      }
    }
  }
  return changed;
}

/** The first snapshot of a task, and the last one taken before a run (label "before: …"). */
export const taskStart = (notes: string, task: string) => snapshots(notes).find((s) => s.task === task);
export const lastBefore = (notes: string) => snapshots(notes).filter((s) => s.label.startsWith("before")).at(-1);
