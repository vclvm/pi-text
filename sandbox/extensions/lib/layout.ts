/**
 * Where everything lives in a project's notes folder (folders.notes/<the project's path under ~>).
 * The root holds what people write and read; the harness keeps its own files in .context/:
 *
 *   current-task.md        the user: the current task
 *   inbox/                 the user, for the agent: logs, dumps, query results of the current task;
 *                          a new task moves them to tasks/<id>/inbox/ (memory.ts archiveInbox)
 *   sources/               the user, for the agent: what outlives tasks (exports, schema dumps)
 *   docs/                  the project's documentation (/document): outlives tasks
 *   tasks/<task id>/       one folder per task: the agent's reports for people
 *                          (<date>_<time>_<2-3 words>_<design|implement|review|test|investigation>.md),
 *                          and task.md, the task's text, once a new task replaced it. The id is when
 *                          `pibox task new` created the task; "initial" before the first one
 *   .context/AGENTS.md     the project's rules (the user writes them once; the agent reads them)
 *   .context/memory.md     the project's memory, .context/memory/<topic>.md its topics
 *   .context/progress.md   the progress of the current task
 *   .context/prompt.txt    the prompt being worked on
 *   .context/scratch/      the agent's working notes (checklists): the only part it may write
 *   .context/archive/      the progress of earlier tasks, and the prompts
 *   .context/state/        how far the memory is merged, sessions, versions, the task's id, the lock
 *
 * `pibox` moves a folder of the earlier layout (AGENTS.md, memory.md, history/, .memory/… in the
 * root) into this one before Pi starts in it (move_layout); this file knows only the new one.
 * Keep the two in step.
 */
import { join } from "node:path";

export const CONTEXT = ".context";

export const taskPath = (notes: string) => join(notes, "current-task.md");
export const inboxDir = (notes: string) => join(notes, "inbox");
export const tasksDir = (notes: string) => join(notes, "tasks");
export const docsDir = (notes: string) => join(notes, "docs");
export const taskDir = (notes: string, id: string) => join(notes, "tasks", id);
export const contextDir = (notes: string) => join(notes, CONTEXT);
export const rulesPath = (notes: string) => join(notes, CONTEXT, "AGENTS.md");
export const memoryPath = (notes: string) => join(notes, CONTEXT, "memory.md");
export const topicsDir = (notes: string) => join(notes, CONTEXT, "memory");
export const progressPath = (notes: string) => join(notes, CONTEXT, "progress.md");
export const promptPath = (notes: string) => join(notes, CONTEXT, "prompt.txt");
export const scratchDir = (notes: string) => join(notes, CONTEXT, "scratch");
export const archiveDir = (notes: string) => join(notes, CONTEXT, "archive");
export const stateDir = (notes: string) => join(notes, CONTEXT, "state");

/** Topic names as the agent sees them: relative to the notes folder. */
export const topicRef = (file: string) => `${CONTEXT}/memory/${file}`;
