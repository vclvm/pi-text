/**
 * The project's own check of the agent's work (changes.ts wires this into Pi; this folder has no
 * index.ts, so Pi doesn't load it as an extension). The user writes it in the project's rules
 * (.context/AGENTS.md, which the agent can't change), under "## Check": one command per line, run in
 * order in the project's root until one fails. Whether the work passes is their exit code, not what
 * the model says. Variables for a check of only what changed:
 *   $CHANGED_FILES  the files changed in this run, relative to the project's root
 *   $MODULES        the folders of the build files (pom.xml, build.gradle, package.json, …) nearest to
 *                   them, comma-separated, "." for the root: mvn -pl "$MODULES" -am test
 * e.g.
 *   ## Check
 *   mvn -B -q -o -pl "$MODULES" -am test
 */
import { execFile } from "node:child_process";
import { existsSync } from "node:fs";
import { dirname, join, sep } from "node:path";

const BUILD_FILES = ["pom.xml", "build.gradle", "build.gradle.kts", "package.json", "pyproject.toml", "go.mod", "Cargo.toml"];
export const OUTPUT_CHARS = 6000;          // of a failure's output, the end, back to the agent

/** The commands under "## Check" in the rules: hints (<!-- … -->), bullets, backticks and code fences
 *  left out; none = no check. */
export function checkCommands(rules: string): string[] {
  const text = rules.replace(/<!--[\s\S]*?-->/g, "");
  const m = text.match(/^##[ \t]+Check[ \t]*$([\s\S]*?)(?=^#{1,2}[ \t]|(?![\s\S]))/im);
  if (!m) return [];
  return m[1].split("\n").map((l) => l.trim())
    .filter((l) => l && !l.startsWith("```"))
    .map((l) => l.replace(/^[-*][ \t]+/, "").replace(/^`(.*)`$/, "$1").trim())
    .filter(Boolean);
}

/** The folders of the build files nearest to the changed files, relative to the root ("." for it). */
export function modulesOf(root: string, files: string[]): string[] {
  const found = new Set<string>();
  for (const file of files) {
    let dir = dirname(file);
    for (;;) {
      if (BUILD_FILES.some((b) => existsSync(join(root, dir, b)))) { found.add(dir === "" ? "." : dir); break; }
      if (dir === "." || dir === "" || dir === sep) break;
      dir = dirname(dir);
    }
  }
  return [...found].sort();
}

export interface CheckResult { ok: boolean; command: string; code: number | null; output: string; seconds: number }

/** Run the commands in order until one fails. */
export async function runCheck(commands: string[], root: string, files: string[], timeoutSeconds: number,
  signal?: AbortSignal): Promise<CheckResult> {
  const env = { ...process.env, CHANGED_FILES: files.join(" "), MODULES: modulesOf(root, files).join(",") };
  const started = Date.now();
  let last: CheckResult = { ok: true, command: "", code: 0, output: "", seconds: 0 };
  for (const command of commands) {
    last = await new Promise<CheckResult>((done) => {
      const child = execFile("bash", ["-o", "pipefail", "-c", command], {
        cwd: root, env, timeout: timeoutSeconds * 1000, maxBuffer: 64 * 1024 * 1024, signal, killSignal: "SIGKILL",
      }, (error, stdout, stderr) => {
        const output = `${stdout}${stderr ? `\n${stderr}` : ""}`.trim();
        const code = error ? (typeof (error as any).code === "number" ? (error as any).code : null) : 0;
        const timedOut = !!error && (error as any).killed && !signal?.aborted;
        done({
          ok: !error, command, code,
          output: timedOut ? `${output}\n[stopped after ${timeoutSeconds} s]` : output,
          seconds: Math.round((Date.now() - started) / 1000),
        });
      });
      child.stdin?.end();
    });
    if (!last.ok) return last;
  }
  return last;
}

/** What the agent is told when the check fails: the command, how it ended, the end of its output. */
export function failureMessage(r: CheckResult, attempt: number, max: number): string {
  const out = r.output.length > OUTPUT_CHARS ? `… ${r.output.slice(-OUTPUT_CHARS)}` : r.output;
  return `[check] The project's check failed after your changes (attempt ${attempt} of ${max}): ` +
    `\`${r.command}\` ended with ${r.code === null ? "no exit code (stopped)" : `exit code ${r.code}`}.\n\n` +
    "```\n" + (out || "(no output)") + "\n```\n\n" +
    "Find the cause and fix it, then finish as before; the check runs again when you are done. " +
    "If the failure has nothing to do with your changes, say so and why, and stop.";
}
