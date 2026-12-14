/**
 * Sandbox guard (defense in depth, not a security boundary):
 *  - the rule: git is the user's. A command that changes a repository (commit, push, merge, rebase,
 *    reset, branch, tag, stash, checkout, a write into .git…) is refused without a dialog, in every
 *    mode. Reading git is free: log, show, diff, blame, branches, tags, remotes, fetch, clone.
 *  - everything else runs without a question: the egress proxy decides what may leave the
 *    container, and the container sees only the mounted folders. Still asking: a recursive delete of
 *    work git doesn't hold, publishing (npm publish, mvn deploy, docker push), a write to the notes
 *    that go into the system prompt, and text the guard can't look into (| sh, eval "$X"), which
 *    could hide a git change.
 *  - write/edit may only touch paths inside PI_SANDBOX_ROOTS (folders separated by ":", default: the
 *    current directory), and not .git or .obsidian
 *  - bash commands: PI_BASH_APPROVAL = "risky" (default) | "all" | "off". "risky" parses the command
 *    (pipes, &&, $(…), sh -c, xargs, find -exec…) and looks at what each part of it does, never at
 *    words in its arguments; "all" asks before every command, "off" before none. Git changes are
 *    refused in all three.
 *  - bash commands get a timeout of PI_BASH_TIMEOUT seconds (default 600) unless the model sets one,
 *    so a command that hangs (a network call that never answers) can't block the agent for ever
 *  - a new Markdown file in a project (not in the notes folder PI_NOTES_DIR) needs approval: notes
 *    and reports belong in the notes folder, outside the repository, or they end up in git
 *  - the files of the notes folder that go into the system prompt (rules, task, memory) are not
 *    written by the agent: write/edit are refused, a bash command writing to them asks. Otherwise
 *    text the agent picked up somewhere could instruct every later session.
 *  - without a UI (pi -p), anything that would need approval is blocked
 */
import type { ExtensionAPI } from "@earendil-works/pi-coding-agent";
import { execFileSync } from "node:child_process";
import { existsSync, realpathSync, statSync } from "node:fs";
import { homedir } from "node:os";
import { basename, dirname, isAbsolute, relative, resolve } from "node:path";

const ROOTS = (process.env.PI_SANDBOX_ROOTS || process.cwd()).split(":").filter(Boolean)
  .map((p) => realpathSync(p));
const MODE = (process.env.PI_BASH_APPROVAL ?? "risky").toLowerCase();
const TIMEOUT = Number(process.env.PI_BASH_TIMEOUT ?? "600");
const WRITE_TOOLS = new Set(["write", "edit"]);
const NOTES_DIR = process.env.PI_NOTES_DIR && existsSync(process.env.PI_NOTES_DIR)
  ? realpathSync(process.env.PI_NOTES_DIR) : "";
const GIT_DIR = /(^|\/)\.git(\/|$)/;
const PROTECTED = /(^|\/)(\.git|\.obsidian)(\/|$)/;
// The task, and the harness's .context/ (rules, memory, progress, state: lib/layout.ts), except the
// agent's own working notes in .context/scratch/
const PROMPT_NOTES = /(^|\/)(current-task\.md|\.context(\/(?!scratch(\/|$)).*)?)$/;

// ------------------------------------------------------------------ git: reading is free, changing is refused

// Subcommands that only read the repository. fetch and clone get commits: they change no branch of
// yours. Anything not here (and not read-only by its arguments below) is refused, aliases included.
const GIT_READ = new Set(["status", "log", "show", "diff", "blame", "annotate", "shortlog", "whatchanged",
  "describe", "name-rev", "rev-parse", "rev-list", "ls-files", "ls-tree", "ls-remote", "cat-file", "grep",
  "show-ref", "show-branch", "for-each-ref", "merge-base", "range-diff", "cherry", "count-objects",
  "verify-commit", "verify-tag", "verify-pack", "check-ignore", "check-attr", "check-mailmap",
  "check-ref-format", "diff-tree", "diff-files", "diff-index", "var", "help", "version", "fsck",
  "format-patch", "archive", "get-tar-commit-id", "merge-tree", "request-pull", "hash-object", "column",
  "fetch", "clone", ""]);
// `git -c key=value`: keys that make git run another program, even for a read.
const GIT_RUNS = /^(alias\.|core\.(pager|sshcommand|hookspath|editor|fsmonitor|askpass)|pager\.|sequence\.editor|diff\.external|(diff|merge|filter)\.[^.]+\.|gpg\.|credential\.|uploadpack\.|receivepack\.|protocol\.|remote\.[^.]+\.(uploadpack|receivepack|vcs)|include)/i;
// gh/glab: what only reads; anything else changes the remote repository (pr create, merge, comment…).
const GH_READ = /^(status|search|(auth|repo|pr|mr|issue|run|ci|pipeline|release|workflow) (status|view|list|diff|checks|watch|clone|download))\b/;
const PUBLISH = new Set(["publish", "unpublish", "deprecate", "owner"]);
// Release tools commit, tag and push.
const RELEASERS = new Set(["semantic-release", "standard-version", "release-it"]);

/** Why this git command changes a repository; "" = it only reads. */
function gitChange(args: string[]): string {
  for (let k = 0; k < args.length && args[k].startsWith("-"); k++) {
    if ((args[k] === "-c" || args[k] === "--config-env") && GIT_RUNS.test(args[k + 1] ?? "")) {
      return `git ${args[k]} ${args[k + 1]}: makes git run another program`;
    }
  }
  const { sub, rest } = gitSub(args);
  const ops = rest.filter((a) => !a.startsWith("-"));
  const has = (re: RegExp) => rest.some((a) => re.test(a));
  let read = GIT_READ.has(sub);
  switch (sub) {
    case "fetch": read = !ops.some((o) => o.includes(":")) && !has(/^--update-head-ok$/); break;  // fetch x:main moves a branch
    case "branch":
      read = !has(/^(-[a-zA-Z]*[dDmMcCfu][a-zA-Z]*|--(delete|move|copy|force|set-upstream-to|unset-upstream|edit-description|track|no-track|create-reflog))(=|$)/)
        && (!ops.length || has(/^(-[a-zA-Z]*[lar][a-zA-Z]*|--(list|all|remotes|contains|no-contains|merged|no-merged|points-at|show-current))(=|$)/));
      break;
    case "tag":
      read = !has(/^(-[a-zA-Z]*[dasmfFue][a-zA-Z]*|--(delete|annotate|sign|message|file|force|local-user|create-reflog|edit))(=|$)/)
        && (!ops.length || has(/^(-[a-zA-Z]*[lnv][a-zA-Z0-9]*|--(list|verify|contains|no-contains|merged|no-merged|points-at))(=|$)/));
      break;
    case "remote": read = !ops.length || ["show", "get-url", "update"].includes(ops[0]); break;
    case "config": read = has(/^(--get|--get-all|--get-regexp|--list|-l|--show-origin|--show-scope|get|list)$/)
      || (ops.length === 1 && !has(/^(--unset|--unset-all|--add|--replace-all|--edit|-e|--rename-section|--remove-section)$/)); break;
    case "stash": case "notes": read = ["list", "show"].includes(ops[0] ?? (sub === "notes" ? "list" : "")); break;
    case "reflog": read = !ops.length || ["show", "exists"].includes(ops[0]); break;
    case "worktree": case "sparse-checkout": read = ops[0] === "list"; break;
    case "submodule": read = !ops.length || ["status", "summary"].includes(ops[0]); break;
    case "bundle": read = ["create", "verify", "list-heads"].includes(ops[0]); break;
    case "symbolic-ref": read = ops.length <= 1 && !has(/^(-d|--delete)$/); break;
    case "lfs": read = ["ls-files", "status", "env", "version", "logs", "fetch"].includes(ops[0]); break;
    case "apply": read = !has(/^(--index|--cached|-3|--3way|--intent-to-add)$/); break;   // patches the work tree only
  }
  return read ? "" : `git ${sub}${ops[0] && ["stash", "remote", "worktree", "submodule", "notes", "reflog"].includes(sub) ? ` ${ops[0]}` : ""}: changes the repository`;
}

// ------------------------------------------------------------------ the parser

const KEYWORDS = new Set(["if", "then", "else", "elif", "fi", "do", "done", "while", "until", "!", "{", "}"]);
const SHELLS = new Set(["sh", "bash", "zsh", "dash", "ksh", "fish"]);
// Commands that write to their (non-option) arguments.
const WRITERS = new Set(["cp", "mv", "install", "ln", "tee", "touch", "mkdir", "rm", "rmdir", "truncate",
  "chmod", "unlink"]);
const WRAPPERS = new Set(["time", "nice", "nohup", "command", "builtin", "exec", "stdbuf", "ionice"]);
const SAFE_TARGETS = /^\/(dev\/(null|stdout|stderr|fd\/\d+|tty)$|tmp(\/|$)|var\/tmp(\/|$))/;

const FOUND = "./found";            // what find -exec gets for {}: unknown until it runs
const DATE = "date-stamp";          // $(date …) in a word: only digits and separators come out of it

interface Simple { words: string[]; writes: string[] }

const TEMP_FILE = "/tmp/mktemp";     // $(mktemp …): a new name in /tmp

const substitution = (inner: string) => {
  const plain = /^\s*(date|mktemp)(\s[^|;&<>`$()]*)?$/.exec(inner);
  return plain?.[1] === "date" ? DATE : plain ? TEMP_FILE : "$(…)";
};

/** Split a shell command into simple commands (also those inside $(…), `…`, <(…)): each with its
 *  words and the files it redirects output to. Returns null when it can't be parsed (unbalanced
 *  quotes or parentheses): such a command asks. */
export function parseCommand(src: string): Simple[] | null {
  const out: Simple[] = [];
  let words: string[] = [], writes: string[] = [], word = "", inWord = false;
  let redirect = false;          // the next word is a redirection target
  const heredocs: string[] = [];
  let i = 0;
  const endWord = () => {
    if (!inWord) return;
    if (redirect) { writes.push(word); redirect = false; } else words.push(word);
    word = ""; inWord = false;
  };
  const endCommand = () => {
    endWord();
    if (words.length || writes.length) out.push({ words, writes });
    words = []; writes = [];
  };
  // The index of the " closing the one at src[from]; a $(…) inside has quotes of its own.
  const closing = (from: number): number => {
    for (let j = from + 1; j < src.length; j++) {
      if (src[j] === "\\") { j++; continue; }
      if (src[j] === '"') return j;
      if (src[j] === "$" && src[j + 1] === "(") {
        const b = balanced(j + 1); if (!b) return -1;
        j = b[1];
      }
    }
    return -1;
  };
  // The text inside a balanced (…) whose "(" is at src[from], and the index of its ")".
  const balanced = (from: number): [string, number] | null => {
    let depth = 0;
    for (let j = from; j < src.length; j++) {
      const c = src[j];
      if (c === "\\") { j++; continue; }
      if (c === "'") { const k = src.indexOf("'", j + 1); if (k < 0) return null; j = k; continue; }
      if (c === '"') { const k = closing(j); if (k < 0) return null; j = k; continue; }
      if (c === "(") depth++;
      else if (c === ")" && --depth === 0) return [src.slice(from + 1, j), j];
    }
    return null;
  };
  const nested = (text: string): boolean => {
    const inner = parseCommand(text);
    if (!inner) return false;
    out.push(...inner);
    return true;
  };
  while (i < src.length) {
    const c = src[i];
    if (c === "\n" && heredocs.length) {                     // skip heredoc bodies
      endCommand();
      let j = i + 1;
      while (heredocs.length && j < src.length) {
        const nl = src.indexOf("\n", j);
        const line = src.slice(j, nl < 0 ? src.length : nl);
        if (line.trim() === heredocs[0]) heredocs.shift();
        j = nl < 0 ? src.length : nl + 1;
      }
      i = j; continue;
    }
    if (c === " " || c === "\t") { endWord(); i++; continue; }
    if (c === "\\") {
      if (src[i + 1] !== "\n") { word += src[i + 1] ?? ""; inWord = true; }
      i += 2; continue;
    }
    if (c === "#" && !inWord) { const nl = src.indexOf("\n", i); i = nl < 0 ? src.length : nl; continue; }
    if (c === "'") {
      const k = src.indexOf("'", i + 1);
      if (k < 0) return null;
      word += src.slice(i + 1, k); inWord = true; i = k + 1; continue;
    }
    if (c === '"') {
      let j = i + 1;
      for (; j < src.length && src[j] !== '"'; j++) {
        if (src[j] === "\\") { word += src[j + 1] ?? ""; j++; continue; }
        if (src[j] === "$" && src[j + 1] === "(" && src[j + 2] !== "(") {
          const b = balanced(j + 1); if (!b || !nested(b[0])) return null;
          word += substitution(b[0]); j = b[1]; continue;
        }
        if (src[j] === "`") {
          const k = src.indexOf("`", j + 1); if (k < 0 || !nested(src.slice(j + 1, k))) return null;
          word += substitution(src.slice(j + 1, k)); j = k; continue;
        }
        word += src[j];
      }
      if (j >= src.length) return null;
      inWord = true; i = j + 1; continue;
    }
    if (c === "$" && src[i + 1] === "(") {
      const b = balanced(i + 1); if (!b) return null;
      if (src[i + 2] !== "(" && !nested(b[0])) return null;   // $((…)) is arithmetic
      word += substitution(b[0]); inWord = true; i = b[1] + 1; continue;
    }
    if (c === "`") {
      const k = src.indexOf("`", i + 1); if (k < 0 || !nested(src.slice(i + 1, k))) return null;
      word += substitution(src.slice(i + 1, k)); inWord = true; i = k + 1; continue;
    }
    if ((c === "<" || c === ">") && src[i + 1] === "(") {          // process substitution
      const b = balanced(i + 1); if (!b || !nested(b[0])) return null;
      endWord(); words.push("/dev/fd/63"); i = b[1] + 1; continue;
    }
    if (c === ">" || c === "<" || (c === "&" && src[i + 1] === ">")) {
      if (inWord && !/^\d+$/.test(word)) endWord();
      word = ""; inWord = false;
      let op = c; i++;
      while (i < src.length && /[<>&|-]/.test(src[i]) && op.length < 3) op += src[i++];
      if (op.startsWith("<<") && !op.startsWith("<<<")) {          // heredoc: remember its end word
        while (src[i] === " ") i++;
        const m = /^(['"]?)([\w.-]+)\1/.exec(src.slice(i));
        if (m) { heredocs.push(m[2]); i += m[0].length; }
        continue;
      }
      if (op.startsWith("<")) { redirect = false; continue; }      // input: reading is fine
      while (src[i] === " ") i++;
      if (op.endsWith("&") && /^[\d-]/.test(src[i] ?? "")) {       // 2>&1, >&2
        while (/[\d-]/.test(src[i] ?? "")) i++;
        continue;
      }
      redirect = true; continue;
    }
    if (c === ";" || c === "&" || c === "|" || c === "\n" || c === "(" || c === ")") {
      endCommand(); i++; continue;
    }
    word += c; inWord = true; i++;
  }
  endCommand();
  return out;
}

const home = homedir();

function expand(path: string): string {
  return path.replace(/^(~|\$HOME|\$\{HOME\})(?=\/|$)/, home);
}

/** A path with the variables we know replaced; those we don't stay, as $NAME. */
function substitute(path: string, vars: Map<string, string>): string {
  return expand(path).replace(/\$(\w+)|\$\{(\w+)\}/g, (raw, a, b) => vars.get(a ?? b) ?? raw);
}

function insideRoots(path: string, cwd: string | null, roots: string[]): boolean {
  const p = expand(path);
  if (SAFE_TARGETS.test(p)) return true;
  if (p.includes("$")) return true;                        // depends on a variable: not known to be outside
  if (!isAbsolute(p) && cwd === null) return true;         // after a cd we couldn't follow: the same
  const abs = resolve(cwd ?? "/", p);
  if (SAFE_TARGETS.test(abs)) return true;
  return roots.some((root) => inside(canonical(abs, "/"), root));
}

/** Strip assignments, keywords and wrappers (env, timeout, xargs, nice, jdk 17 …): [command, ...args]. */
function core(words: string[]): string[] {
  let w = [...words];
  for (;;) {
    while (w.length && (/^[A-Za-z_]\w*=/.test(w[0]) || KEYWORDS.has(w[0]))) w.shift();
    if (!w.length) return w;
    const name = basename(w[0]);
    if (WRAPPERS.has(name)) { w.shift(); while (w[0]?.startsWith("-")) w.shift(); continue; }
    if (name === "timeout") { w.shift(); while (w[0]?.startsWith("-")) w.shift(); w.shift(); continue; }
    if (name === "env") {
      w.shift();
      while (w.length && (w[0].startsWith("-") || /^[A-Za-z_]\w*=/.test(w[0]))) w.shift();
      if (!w.length) return ["env"];
      continue;
    }
    if (name === "jdk" && /^\d+$/.test(w[1] ?? "")) { w = w.slice(2); continue; }   // `jdk 17 mvn test`
    if (name === "npx" || name === "bunx") {                                        // `npx -y semantic-release`
      w.shift();
      while (w[0]?.startsWith("-")) { const o = w.shift()!; if (/^(-p|--package)$/.test(o)) w.shift(); }
      continue;
    }
    if (name === "xargs") {
      w.shift();
      while (w[0]?.startsWith("-")) { const o = w.shift()!; if (/^-[nIPdLsEa]$/.test(o)) w.shift(); }
      if (!w.length) return ["echo"];                                                // xargs alone: echo
      continue;
    }
    return w;
  }
}

function gitSub(args: string[]): { sub: string; rest: string[] } {
  let k = 0;
  while (k < args.length && args[k].startsWith("-")) {
    k += /^(-C|-c|--git-dir|--work-tree|--namespace)$/.test(args[k]) ? 2 : 1;   // options with a value
  }
  return { sub: args[k] ?? "", rest: args.slice(k + 1) };
}

const git = (from: string, ...args: string[]) => execFileSync("git",
  ["--no-optional-locks", "-c", "core.fsmonitor=false", "-C", from, ...args],
  { encoding: "utf8", timeout: 5000, stdio: ["ignore", "pipe", "ignore"] }).trim();

/** Can a recursive delete of `target` be undone? There is nothing to undo in /tmp, outside the
 *  mounted folders (the container's own disk) or when it isn't there. Yes in the project's own notes folder, which is the agent's to keep, and in a git work tree
 *  when nothing under it is uncommitted: git has all of it, and what it ignores (target/,
 *  node_modules/) gets built again. Never the whole work tree or notes folder, whatever git says:
 *  that is not a cleanup. */
function undoable(target: string, cwd: string | null, roots: string[]): boolean {
  if (target === FOUND || target.includes("$") || (cwd === null && !isAbsolute(target))) return false;
  if (!insideRoots(target, cwd, roots)) return true;
  const glob = target.search(/[*?[]/);
  const base = glob < 0 ? target : target.slice(0, target.lastIndexOf("/", glob) + 1) || ".";
  const abs = canonical(resolve(cwd ?? "/", base), "/");
  const notes = process.env.PI_PROJECT_NOTES;
  if (notes) {
    const folder = canonical(notes, "/");
    if (abs === folder) return false;
    if (inside(abs, folder)) return true;
  }
  if (cwd !== null && abs === canonical(cwd, "/")) return false;
  if (glob < 0 && !existsSync(abs)) return true;
  if (/(^|\/)\.git(\/|$)/.test(abs) || /(^|\/)\.[*?[]/.test(target)) return false;
  let probe = abs;
  while (!(existsSync(probe) && statSync(probe).isDirectory()) && dirname(probe) !== probe) probe = dirname(probe);
  try {
    const top = canonical(git(probe, "rev-parse", "--show-toplevel"), "/");
    if (abs === top || !inside(abs, top)) return false;
    const spec = relative(top, canonical(resolve(cwd ?? "/", glob < 0 ? target : base), "/")) +
      (glob < 0 ? "" : `/${target.slice(base === "." ? 0 : base.length)}`);
    return git(top, "status", "--porcelain", "--untracked-files=all", "--", spec) === "";
  } catch {
    return SAFE_TARGETS.test(abs);                 // no git: scratch space, or no way to tell
  }
}

/** Does this path in the notes folder end up in the system prompt, or decide what does? */
export function promptNote(target: string, notes: string = NOTES_DIR): boolean {
  return !!notes && inside(target, notes) && PROMPT_NOTES.test(relative(notes, target));
}

export interface Verdict { deny: string[]; ask: string[] }

/** What `command` does that is refused (it changes git) or asks (in "risky" mode). */
export function assess(command: string, roots: string[] = ROOTS, cwd: string = process.cwd(),
                       notes: string = NOTES_DIR): Verdict {
  const parsed = parseCommand(command);
  if (!parsed) return { deny: [], ask: ["the command can't be parsed (unbalanced quotes or parentheses)"] };
  const deny = new Set<string>(), ask = new Set<string>();
  let dir: string | null = cwd;
  const queue = [...parsed];
  const vars = new Map<string, string>([["HOME", home]]);
  for (const name of ["PI_PROJECT_NOTES", "PI_NOTES_DIR"]) {
    const value = process.env[name];
    if (value) vars.set(name, value);
  }
  if (dir) vars.set("PWD", dir);
  const known = (path: string) => substitute(path, vars);
  // Everything that writes comes through here: only what is really written counts, not any word
  // of the command.
  const written = (path: string) => {
    const p = known(path);
    const abs = p.includes("$") || (dir === null && !isAbsolute(p)) ? p : canonical(resolve(dir ?? "/", p), "/");
    if (notes && !abs.includes("$") && promptNote(abs, notes)) {
      ask.add(`writes ${path}, which goes into the system prompt of later sessions`);
    }
    if (GIT_DIR.test(p) || GIT_DIR.test(abs)) deny.add(`writes ${path}: .git is changed by the user only`);
  };
  while (queue.length) {
    const { words, writes } = queue.shift()!;
    writes.forEach(written);
    const w = core(words);
    if (!w.length) {                                       // F=/some/path, for the commands after it
      for (const word of words) {
        const m = /^([A-Za-z_]\w*)=(.*)$/s.exec(word);
        if (m) vars.set(m[1], known(m[2]));
      }
      continue;
    }
    const name = basename(w[0]);
    const args = w.slice(1);
    const operands = args.filter((a) => !a.startsWith("-"));
    const sub = operands[0] ?? "";
    if (name === "cd" || name === "pushd") {
      const to = operands[0];
      const target = to === undefined ? home : known(to);
      dir = target.includes("$") ? null : resolve(dir ?? "/", target);
      if (dir) vars.set("PWD", dir); else vars.delete("PWD");
      continue;
    }
    if (name === "git") {
      const why = gitChange(args);
      if (why) deny.add(why);
    }
    if (/^(gh|glab|hub)$/.test(name) && !(GH_READ.test(operands.slice(0, 2).join(" "))
        || (sub === "api" && !args.some((a) => /^(-X|--method|-f|-F|--field|--raw-field|--input)/.test(a))))) {
      deny.add(`${name} ${operands.slice(0, 2).join(" ")}: changes the remote repository`);
    }
    if (["npm", "pnpm", "yarn"].includes(name) && sub === "version" && !args.includes("--no-git-tag-version")) {
      deny.add(`${name} version: commits and tags (--no-git-tag-version only changes package.json)`);
    }
    if (RELEASERS.has(name) || (name === "lerna" && /^(version|publish)$/.test(sub)) || (name === "cz" && sub === "bump")) {
      deny.add(`${name}: commits, tags and pushes a release`);
    }
    if (/^(mvn|mvnw)$/.test(name) && args.some((a) => /^release:/.test(a))) deny.add(`${name} release: commits, tags and pushes`);
    if (/^(gradle|gradlew)$/.test(name) && args.includes("release")) deny.add(`${name} release: commits, tags and pushes`);
    if (name === "eval") {
      const inner = args.join(" ").includes("$") ? null : parseCommand(args.join(" "));
      if (inner) queue.push(...inner); else ask.add("eval runs text it can't look into");
    }
    if (SHELLS.has(name) || name === "source" || name === ".") {
      const c = args.indexOf("-c");
      if (c >= 0 && args[c + 1] !== undefined) {
        const inner = parseCommand(args[c + 1]);
        if (inner) queue.push(...inner); else ask.add(`${name} -c with a command that can't be parsed`);
      } else if (!operands.length) {
        ask.add(`${name} runs whatever comes from its input`);
      }
    }
    const recoverable = (paths: string[]) => paths.length > 0 && paths.every((p) => undoable(known(p), dir, roots));
    if (name === "rm" && args.some((a) => /^-[a-zA-Z]*[rR]/.test(a) || a === "--recursive") && !recoverable(operands)) {
      ask.add("rm -r: deletes recursively, and git can't bring all of it back");
    }
    if (name === "find") {
      const start = args.slice(0, Math.max(0, args.findIndex((a) => /^[-(!]/.test(a))));
      if (args.includes("-delete")) {
        start.forEach(written);
        if (!recoverable(start)) ask.add("find -delete: deletes files git can't bring back");
      }
      args.forEach((a, at) => { if (a.startsWith("-fprint") || a === "-fls") written(args[at + 1] ?? ""); });
      args.forEach((a, at) => {
        if (!["-exec", "-execdir", "-ok", "-okdir"].includes(a)) return;
        const end = args.findIndex((x, k) => k > at && (x === ";" || x === "+"));
        queue.push({ words: args.slice(at + 1, end < 0 ? undefined : end).map((x) => x === "{}" ? FOUND : x), writes: [] });
      });
    }
    if (["npm", "pnpm", "yarn", "bun", "twine", "cargo"].includes(name) && PUBLISH.has(sub)) {
      ask.add(`${name} ${sub}: publishes`);
    }
    if (/^(mvn|mvnw|gradle|gradlew)$/.test(name) && args.some((a) => /^(deploy|publish\w*|[\w.-]+:deploy(-file)?)$/.test(a))) {
      ask.add(`${name}: deploys or publishes`);
    }
    if (name === "docker" && sub === "push") ask.add("docker push: publishes an image");
    if (name === "dd") {
      const of = args.find((a) => a.startsWith("of="));
      if (of) written(of.slice(3));
    }
    if ((name === "sed" || name === "perl") && args.some((a) => /^-[a-zA-Z]*i/.test(a) || a.startsWith("--in-place"))) {
      operands.slice(1).forEach(written);
    }
    if (WRITERS.has(name)) {
      // cp, install and ln read their sources: only the last operand, or -t, is written.
      const into = args.find((a, at) => args[at - 1] === "-t" || args[at - 1] === "--target-directory")
        ?? args.find((a) => a.startsWith("--target-directory="))?.split("=")[1];
      const copies = ["cp", "install", "ln"].includes(name) && !(name === "install" && args.includes("-d"));
      const targets = name === "chmod" ? operands.slice(1)
        : !copies ? operands
        : into !== undefined ? [into]
        : operands.length > 1 ? operands.slice(-1) : ["."];
      targets.forEach(written);
    }
    if (name === "tar" && args.some((a) => /^-?[a-zA-Z]*x/.test(a))) {
      const at = args.findIndex((a) => a === "-C" || a === "--directory");
      if (at >= 0) written(args[at + 1] ?? "");
    }
    if (name === "unzip") {
      const at = args.indexOf("-d");
      if (at >= 0) written(args[at + 1] ?? "");
    }
  }
  return { deny: [...deny], ask: [...ask] };
}

/** Why `command` needs approval in "risky" mode; empty = it doesn't. */
export const riskReasons = (...a: Parameters<typeof assess>) => assess(...a).ask;
/** Why `command` is refused: it changes git; empty = it isn't. */
export const denyReasons = (...a: Parameters<typeof assess>) => assess(...a).deny;

/** Resolve symlinks of the longest existing prefix, so "./link/../../x" can't escape. */
function canonical(path: string, cwd: string): string {
  const abs = resolve(cwd, path);
  let probe = abs;
  for (;;) {
    try {
      return resolve(realpathSync(probe), relative(probe, abs));
    } catch {
      const parent = dirname(probe);
      if (parent === probe) return abs;
      probe = parent;
    }
  }
}

function inside(target: string, root: string): boolean {
  const rel = relative(root, target);
  return rel === "" || (!rel.startsWith("..") && !isAbsolute(rel));
}

export default function (pi: ExtensionAPI) {
  const approved = new Set<string>();

  pi.on("session_start", async (_event, ctx) => {
    if (ctx.hasUI) ctx.ui.notify(`sandbox-guard: ${ROOTS.join(", ")}; bash approval: ${MODE}; bash timeout: ${TIMEOUT}s`, "info");
  });

  pi.on("tool_call", async (event, ctx) => {
    const input = event.input as Record<string, unknown>;

    if (WRITE_TOOLS.has(event.toolName)) {
      const path = typeof input.path === "string" && input.path ? input.path : ".";
      const target = canonical(path, ctx.cwd);
      if (!ROOTS.some((root) => inside(target, root))) {
        return { block: true, reason: `Path "${path}" is outside ${ROOTS.join(", ")}` };
      }
      if (PROTECTED.test(target)) {
        return { block: true, reason: `"${path}" is protected: .git and .obsidian are changed by the user only` };
      }
      if (promptNote(target)) {
        return { block: true, reason: `"${path}" goes into the system prompt: only the user and the automatic memory update change it. Keep your own notes in .context/scratch/<task>.md` };
      }
      if (NOTES_DIR && event.toolName === "write" && /\.md$/i.test(target) && !inside(target, NOTES_DIR)
          && !existsSync(target)) {
        const notes = process.env.PI_PROJECT_NOTES || NOTES_DIR;
        const reason = `Notes, plans and reports go into the project's notes folder ${notes}, not into the repository`;
        if (!ctx.hasUI) return { block: true, reason };
        const choice = await ctx.ui.select(
          `New Markdown file in the repository:\n\n${target}\n\nNotes and reports belong in ${notes} (outside git).`,
          ["Allow (it is a deliverable, e.g. docs I asked for)", "Deny"]);
        if (!choice?.startsWith("Allow")) return { block: true, reason: `Denied by the user. ${reason}` };
      }
      return undefined;
    }

    if (event.toolName !== "bash") return undefined;
    // A command that hangs (a network call that never answers) must not block the agent for ever.
    if (TIMEOUT > 0 && (typeof input.timeout !== "number" || input.timeout <= 0)) input.timeout = TIMEOUT;
    const command = String(input.command ?? "");
    const verdict = assess(command, ROOTS, ctx.cwd);
    if (verdict.deny.length) {
      return { block: true, reason: `Refused: ${verdict.deny.join("; ")}. Git is changed by the user only: `
        + "leave the changes in the work tree and say what to commit. Reading git (log, show, diff, blame, branch, fetch) is free." };
    }
    if (MODE === "off") return undefined;
    const reasons = MODE === "all" ? [] : verdict.ask;
    if (MODE !== "all" && !reasons.length) return undefined;
    if (approved.has(command)) return undefined;
    if (!ctx.hasUI) {
      return { block: true, reason: `Command needs approval, but no UI is available${reasons.length ? `: ${reasons.join("; ")}` : ""}` };
    }
    const why = reasons.map((r) => `⚠️  ${r}`).join("\n");
    const choice = await ctx.ui.select(
      `${reasons.length ? "Risky" : "Run"} command in ${ctx.cwd}:\n\n${command}\n${why ? `\n${why}\n` : ""}`,
      ["Allow once", "Allow this exact command for the session", "Deny"],
    );
    if (choice === "Allow this exact command for the session") approved.add(command);
    if (choice?.startsWith("Allow")) return undefined;
    return { block: true, reason: "Denied by the user" };
  });
}
