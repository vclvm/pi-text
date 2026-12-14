/**
 * What the agent changed, and the project's own check of it. Only with PI_PROJECT_NOTES (pibox run).
 *  - Before each of your prompts the project's files are snapshot into shadow git repositories in the
 *    notes folder (lib/snapshots.ts): the project's own .git is never touched.
 *  - /changes [run|task]: what changed since the last prompt (run) or since the task began, with the
 *    whole diff in a file of the task's folder. /undo [run|task]: put the files back as they were
 *    then (after asking; undoing is itself undone by /undo again). The agent is told.
 *  - Before a run that changed files ends, the commands under "## Check" in the project's rules run
 *    (lib/check.ts). If one fails, the agent is told and goes on in the same run, at most
 *    PI_CHECK_RETRIES times (2); the exit code decides, not the model. /check [status|on|off|run].
 */
import type { ExtensionAPI, ExtensionContext } from "@earendil-works/pi-coding-agent";
import { execFileSync } from "node:child_process";
import { mkdirSync, readFileSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import { checkCommands, failureMessage, runCheck } from "./lib/check.ts";
import { rulesPath, taskDir } from "./lib/layout.ts";
import { taskId } from "./lib/memory.ts";
import { stamp } from "./lib/prompts.ts";
import { changes, lastBefore, patch, restore, snapshot, taskStart, type Change, type Snapshot } from "./lib/snapshots.ts";

const NOTES = process.env.PI_PROJECT_NOTES || "";
const RETRIES = Number(process.env.PI_CHECK_RETRIES ?? 2);
const TIMEOUT = Number(process.env.PI_CHECK_TIMEOUT ?? 900);
const SHOWN = 25;                                  // files listed in a message; the rest are counted

function rootOf(cwd: string): string {
  try {
    return execFileSync("git", ["rev-parse", "--show-toplevel"], { cwd, encoding: "utf8", stdio: ["ignore", "pipe", "ignore"] }).trim() || cwd;
  } catch {
    return cwd;
  }
}

const rulesText = () => { try { return readFileSync(rulesPath(NOTES), "utf8"); } catch { return ""; } };
const firstLine = (s: string) => s.trim().split("\n")[0].slice(0, 80);

function listed(list: Change[]): string {
  const sign = { A: "+", M: "~", D: "-" } as const;
  const lines = list.slice(0, SHOWN).map((c) => `${sign[c.status]} ${c.path}`);
  if (list.length > SHOWN) lines.push(`… and ${list.length - SHOWN} more`);
  return lines.join("\n");
}

export default function (pi: ExtensionAPI) {
  if (!NOTES) return;
  let root = "";
  let before: Snapshot | undefined;               // this run's, taken before your prompt
  let attempts = 0;                               // failed checks in this run
  let checking = true;                            // /check off

  const say = (ctx: ExtensionContext, text: string, level: "info" | "warning" = "info") => {
    if (!ctx.hasUI) return;
    try { ctx.ui.notify(text, level); } catch { /* the session was replaced meanwhile */ }
  };
  const status = (ctx: ExtensionContext, text?: string) => {
    if (!ctx.hasUI) return;
    try { ctx.ui.setStatus("changes", text); } catch { /* the session was replaced meanwhile */ }
  };
  const take = async (ctx: ExtensionContext, label: string): Promise<Snapshot | undefined> => {
    status(ctx, "📸 snapshot of the project's files");
    try {
      return await snapshot(NOTES, root, label, taskId(NOTES));
    } catch (e) {
      say(ctx, `snapshot failed (/changes and /undo miss this run): ${e instanceof Error ? e.message : e}`, "warning");
      return undefined;
    } finally {
      status(ctx, undefined);
    }
  };
  const base = (which: string): Snapshot | undefined =>
    which === "task" ? taskStart(NOTES, taskId(NOTES)) : lastBefore(NOTES);

  pi.on("session_start", async (_event, ctx) => { root = rootOf(ctx.cwd); });

  pi.on("before_agent_start", async (event, ctx) => {
    if (event.messageType !== "user") return;
    attempts = 0;
    before = await take(ctx, `before: ${firstLine(event.prompt)}`);
  });

  // The check: before the run ends, on what it changed
  pi.on("agent_before_settle", async (event, ctx) => {
    if (event.outcome !== "completed" || !before || !checking) return;
    const commands = checkCommands(rulesText());
    if (!commands.length) return;
    const after = await take(ctx, "after: the agent's run");
    if (!after) return;
    const changed = (await changes(NOTES, root, before, after)).filter((c) => c.status !== "D").map((c) => c.path);
    if (!changed.length) return;
    if (attempts >= RETRIES) {
      say(ctx, `check: still failing after ${RETRIES} attempts of the agent: over to you (/check run to try again)`, "warning");
      return;
    }
    status(ctx, `✔︎ check: ${commands[0]}${commands.length > 1 ? ` (+${commands.length - 1})` : ""}`);
    const r = await runCheck(commands, root, changed, TIMEOUT, ctx.signal).finally(() => status(ctx, undefined));
    if (r.ok) {
      say(ctx, `check passed (${r.seconds} s): ${commands.join(" && ")}`);
      return;
    }
    attempts++;
    say(ctx, `check failed (${r.seconds} s): ${r.command}: the agent goes on (${attempts}/${RETRIES})`, "warning");
    return {
      entries: [{ type: "custom_message" as const, customType: "pibox-check", content: failureMessage(r, attempts, RETRIES), display: true }],
      continue: true,
    };
  });

  pi.registerCommand("changes", {
    description: "what the agent changed: run (since your last prompt, default) | task (since the task began); the diff goes into the task's folder",
    getArgumentCompletions: (p) => ["run", "task"].filter((a) => a.startsWith(p.trim())).map((a) => ({ value: a, label: a })),
    handler: async (args, ctx) => {
      const which = args.trim() || "run";
      const from = base(which);
      if (!from) return say(ctx, `no snapshot ${which === "task" ? "of this task" : "of a run"} yet`);
      const now = await take(ctx, "now: /changes");
      if (!now) return;
      const list = await changes(NOTES, root, from, now);
      if (!list.length) return say(ctx, `nothing changed since ${from.label} (${from.at.slice(0, 16).replace("T", " ")})`);
      const dir = taskDir(NOTES, taskId(NOTES));
      mkdirSync(dir, { recursive: true });
      const file = join(dir, `${stamp()}_changes.patch`);
      writeFileSync(file, await patch(NOTES, root, from, now));
      say(ctx, `${list.length} file(s) changed since ${from.label} (${from.at.slice(0, 16).replace("T", " ")}):\n${listed(list)}\nthe diff: ${file}`);
    },
  });

  pi.registerCommand("undo", {
    description: "put the project's files back: run (as before your last prompt, default) | task (as when the task began); /undo again undoes it",
    getArgumentCompletions: (p) => ["run", "task"].filter((a) => a.startsWith(p.trim())).map((a) => ({ value: a, label: a })),
    handler: async (args, ctx) => {
      if (!ctx.isIdle()) return say(ctx, "the agent is working: stop it first (Esc), then /undo", "warning");
      const which = args.trim() || "run";
      const to = base(which);
      if (!to) return say(ctx, `no snapshot ${which === "task" ? "of this task" : "of a run"} to go back to`);
      const now = await take(ctx, `before: /undo ${which}`);       // a "before" snapshot: /undo again goes back here
      if (!now) return;
      const list = await changes(NOTES, root, to, now);
      if (!list.length) return say(ctx, `nothing to undo: the files are as they were before ${to.label}`);
      if (ctx.hasUI) {
        const choice = await ctx.ui.select(
          `Put back ${list.length} file(s) as they were before ${to.label} (${to.at.slice(0, 16).replace("T", " ")})?\n\n${listed(list)}`,
          [`Undo (${list.length} files)`, "Cancel"]);
        if (choice !== `Undo (${list.length} files)`) return say(ctx, "undo cancelled");
      }
      await restore(NOTES, root, to, now);
      pi.sendMessage({
        customType: "pibox-undo", display: true,
        content: `[undo] The user put the project's files back as they were before "${to.label}". These changed: ` +
          `${list.map((c) => c.path).join(", ")}. Your edits to them since then are gone: read a file again before you change it.`,
      }, { deliverAs: "nextTurn" });
      say(ctx, `undone: ${list.length} file(s) as before ${to.label}; /undo again brings them back`);
    },
  });

  pi.registerCommand("check", {
    description: "the project's check (\"## Check\" in its rules): status | on | off | run (now, on the changes of the last run)",
    getArgumentCompletions: (p) => ["status", "on", "off", "run"].filter((a) => a.startsWith(p.trim())).map((a) => ({ value: a, label: a })),
    handler: async (args, ctx) => {
      const what = args.trim() || "status";
      const commands = checkCommands(rulesText());
      if (what === "on" || what === "off") {
        checking = what === "on";
        return say(ctx, `check ${what}${checking && !commands.length ? ": but the rules have no \"## Check\" section yet (pibox task edit rules)" : ""}`);
      }
      if (what === "run") {
        if (!commands.length) return say(ctx, "no \"## Check\" section in the rules (pibox task edit rules)", "warning");
        const from = lastBefore(NOTES), now = await take(ctx, "now: /check run");
        const files = from && now ? (await changes(NOTES, root, from, now)).filter((c) => c.status !== "D").map((c) => c.path) : [];
        status(ctx, `✔︎ check: ${commands[0]}`);
        const r = await runCheck(commands, root, files, TIMEOUT).finally(() => status(ctx, undefined));
        return say(ctx, r.ok ? `check passed (${r.seconds} s)` : `check failed (${r.seconds} s): ${r.command}, exit ${r.code}\n${r.output.slice(-1500)}`,
          r.ok ? "info" : "warning");
      }
      say(ctx, commands.length
        ? `check ${checking ? "on" : "off"}: ${commands.join(" && ")} (before a run that changed files ends; at most ${RETRIES} more tries for the agent)`
        : "no check: write the commands under \"## Check\" in the project's rules (pibox task edit rules)");
    },
  });
}
