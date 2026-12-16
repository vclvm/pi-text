# mlhs: the minimal harness

mlhs is a read-only agent harness for investigations, designs, reviews and documentation. It reads
your project (code, git history of every branch, Jira, Confluence, the public web) and writes only
into the project's notes folder (`~/mlhs_workspace/<project>` by default), outside the
repository. It has no shell and never changes the repository.

It talks to your model through an OpenAI-compatible router. Models that the router doesn't let use
native tool calls work too: mlhs describes the tools in the prompt and reads the calls back from the
model's text (`bridge.py`), with re-asks, a finish check, rate-limit waits and recovery.

Contents:
1. [Install and the first run on the Mac](#1-install-and-the-first-run-on-the-mac)
2. [Configuration](#2-configuration)
3. [Working with it](#3-working-with-it)
4. [The case file: staying on the question](#4-the-case-file-staying-on-the-question)
5. [Tasks, inbox, sources, memory](#5-tasks-inbox-sources-memory)
6. [What the model can do](#6-what-the-model-can-do)
7. [Security](#7-security)
8. [Files](#8-files)
9. [Troubleshooting](#9-troubleshooting)
10. [Development](#10-development)

---

## 1. Install and the first run on the Mac

```bash
git clone <mlhs repository> ~/src/mlhs && cd ~/src/mlhs
./install.sh                       # ~/.mlhs/venv; the mlhs command in ~/.local/bin
mlhs init                          # the settings by questions (below)
mlhs config show                   # router, models, Jira, Confluence, proxy, tokens (masked) and where from
```

`install.sh` needs Python 3.11 or newer (`--python /path/to/python3` picks one), installs nothing
system-wide, and follows your pip configuration (company index, proxy). It copies mlhs into
`~/.mlhs/venv`, and mlhs runs from there: the checkout can move or change without touching the
installed one. Run it again after `git pull` to install the new code. If `~/.local/bin` isn't in
your PATH it says what to add.

`mlhs init` asks for everything mlhs needs, in this order: the proxy for what goes outside the
company network; your company's CA certificates (a `.crt`/`.pem` file or a folder of them, tried at
once: it says how many it loaded); the router's URL and key (tried at once: it lists the router's
models); the models to use with their context window and reply size, and the default one; the
projects and notes folders; Jira's and Confluence's URL and token (each tried: it says who you are
logged in as, or what failed: a refused token, a redirect to a login page, no connection); the web
tools. Each question shows the current value under it (`now:`) and takes the answer on the next
line: Enter keeps it, an answer replaces it, `-` clears it; tokens are typed hidden and shown
masked. When a check fails you can type the values again or keep them. Run it again to change
anything: the same questions, with the file's values. What it doesn't ask (`bridge`, `focus`, the
web's hosts, `network.no_proxy`, `sandbox_reads`) stays as it is in the file (§2). `--no-check`
skips the tries.

Stopped midway (Ctrl+C, a closed terminal), it continues where it stopped: each answer goes at once
into `~/.mlhs/config.yaml.draft` (0600: it may hold tokens), the next `mlhs init` offers to replay
them and asks only the rest; nothing is written to the config until the last answer.

Then, in a project:

```bash
cd ~/Projects/<project>
mlhs where                         # the project, its notes folder, the model, the sandbox
mlhs sandbox test                  # Seatbelt on this Mac: each check ok, then it is used by itself
mlhs                               # interactive; /help lists the commands
```

A first round worth doing:

| Try | What it shows |
|---|---|
| a question about the code | the router is reachable through the proxy, GLM and the bridge's protocol work |
| `/task new`, write the task, `/investigate` | the case opens, you confirm it, the report lands in `tasks/<id>/`, the check and the critic run |
| a hint typed while it works (`»`) | it reaches the agent at its next step |
| `jira_related` on a real ticket (ask for it) | the epic field of your Jira is found, the tree is complete |
| `web_fetch` of a public page | names resolve on the Mac (behind a proxy they may not: see §9) |
| `/thinking max` on a hard question | how GLM answers to the levels |
| a long investigation | the checkpoints and the budget: are 8 and 80 right for GLM? |

## 2. Configuration

`~/.mlhs/config.yaml` (`MLHS_CONFIG` points elsewhere), written by `mlhs init`. It holds tokens: keep it readable only by you;
mlhs refuses it otherwise (`chmod 600`). `mlhs config path` prints where it is.

| Key | Default | What |
|---|---|---|
| `model.url` | | the router: a base URL (…/v1) or a full endpoint |
| `model.key` | | its API key |
| `model.default` | the first listed | the model mlhs starts with |
| `model.list` | | `{id, contextWindow, maxTokens}` per model: compaction and the reply's room use them |
| `bridge` | `{}` | the bridge's settings (`Settings.from_env` in `bridge.py`): `MODEL_PARAMS` (request fields per model id or glob), `FINISH_CHECK`, `MIN_REQUEST_INTERVAL`, `RECOVER`… Without `MODEL_PARAMS`, mlhs sends the makers' recommended values for thinking models: `glm*` temperature 1.0, top_p 0.95, reasoning_effort high; `qwen*` temperature 1.0, top_p 0.95, top_k 20, min_p 0, presence_penalty 0; `gemma*` temperature 1.0, top_p 0.95, top_k 64. An entry of the same pattern in the config replaces one of these. `mlhs config show` lists what each model gets |
| `workspace.notes` | `~/mlhs_workspace` | the notes of all projects, outside their repositories |
| `workspace.projects` | `~/Projects` | a project maps to `<notes>/<its path below this folder>` |
| `jira.url`, `jira.token` | | Jira; a token `email:api-token` (Cloud) goes as Basic, any other as Bearer |
| `confluence.url`, `confluence.token` | | the same for Confluence |
| `web.enabled` | `true` | the web tools |
| `web.searxng` | | a SearXNG for searching; empty: DuckDuckGo |
| `web.max_chars` | `20000` | characters of a page per `web_fetch` (the rest with `offset`) |
| `web.trusted_hosts` | `[]` | fetched without asking (a name covers its subdomains) |
| `web.deny` | `[]` | never fetched |
| `sandbox` | `auto` | Seatbelt: `auto` once `mlhs sandbox test` passed, `on`, `off` |
| `sandbox_reads` | `[]` | more folders Seatbelt lets mlhs read (only if the test says something is refused) |
| `focus.budget` | `80` | tool calls of a case before it is told to write the report |
| `focus.checkpoint` | `8` | calls without new evidence before a checkpoint; twice that asks you |
| `focus.verify` | `true` | check what a case's report cites before the run ends |
| `focus.critic` | `true` | then a fresh-context critic of the report |
| `network.proxy` | | a proxy for what goes outside: a host that resolves to an internal address (LAN, VPN, localhost) or has no domain is reached directly, any other (and one the Mac can't resolve) through it; empty: `HTTPS_PROXY`, or direct |
| `network.no_proxy` | `[]` | hosts reached directly anyway (subdomains included); never fetched by the web tools |
| `network.ca_certs` | | empty: the system's certificates (the Keychain); your company's CA as a `.crt`/`.pem`/`.cer` file (PEM or DER, one or many certificates) or a folder of them, plus the public CAs; `off`: only the public CAs |

The environment wins over the file for `MLHS_MODEL_URL`, `MLHS_MODEL`, `MLHS_MODEL_KEY`,
`MLHS_JIRA_URL`, `MLHS_JIRA_TOKEN`, `MLHS_CONFLUENCE_URL`, `MLHS_CONFLUENCE_TOKEN` (meant for CI).

## 3. Working with it

`mlhs` in a project starts the interactive mode; `mlhs -c` continues the project's last
conversation; `mlhs ask "…"` answers one question (`mlhs ask "/investigate …"` runs a command).

The input line: Enter sends, Esc then Enter starts a new line, Tab completes commands.

| Key | While the agent works | At the prompt |
|---|---|---|
| Ctrl+C | stops it | clears what is typed; on an empty line quits, saving the project memory first; again while it saves: quits without it |
| Ctrl+D, `/quit` | | quits, saving the project memory first |

Saving the memory on the way out distills the current task's case as far as it has got, and finished
tasks' cases not saved yet; an unchanged case costs no request (the case keeps a fingerprint of what
went in). Skipped with Ctrl+C, it is offered at the next start (`/memory distill`). There is no full-screen UI: the terminal's own selection, copy and
scrollback work. Answers are rendered as Markdown block by block. The line under the input shows the
model, how full its context is, the task and the conversation's length. mlhs uses only your
terminal's own colours: no grey, no dim, no backgrounds, no underline; what stands out is bold, so it
reads on a light theme as on a dark one.

What is what on the screen:

```
› why does the retry give up?           your message
── mlhs ────────────────────────────    the agent's turn begins
│ Reading the retry config.             what it says while it works
│ → read src/Retry.java                 a tool call
│   ✓ src/Retry.java: lines 1-80 of 80  its result
│ ◆ check of the report: …              the harness: checks, critic, checkpoints, your hints
                                        
The answer, as Markdown                 when it is done, without the bar
── 12,345 tokens of context · …         the turn's cost
```

The two lines under the input are the status: the model, how full the context is, the task, the
case (calls of its budget, calls since new evidence, evidence found) and, while the agent works,
what it does right now: how long it has been thinking and how much (`thinking 2m15s, 8.4k
characters`), with the last words of it on a line of their own, writing, running a tool, and
`nothing from the model for 45s` when the stream goes quiet; the last line, what the keys do now.
After a step, the transcript keeps one line of its thinking (`(thought 2m15s, …)`); `/thoughts`
shows the thinking itself. A model that thinks without end is stopped by the bridge at 70% of the
reply's room (`REASONING_BUDGET`) and asked to act; one that sends nothing for 2 minutes is asked
again.

**While the agent works** the input line stays (`»`): a line typed there reaches the agent after its
current step, without stopping it; a line starting with `+` waits for the end of the run and goes
next (`+/case`, `+now write the report`); `/case` shows the case at once.

| Command | What |
|---|---|
| `/design [focus]`, `/investigate [question]`, `/review [focus]`, `/document [what]` | the kind of work; the report goes into the task's folder (`docs/` for `/document`). `/investigate` and `/review` open a case first |
| `/task [status\|new [--keep file…]]` | the current task; `new` archives it with its `inbox/` and starts a new one and a new conversation |
| `/case` | the task's case file |
| `/thoughts` | the model's thinking of the current (or last) step, in full; works while the agent works too |
| `/inbox [clean <task>\|older <days>\|all]` | what `inbox/` and finished tasks' files take; deleting them after you confirm |
| `/memory [distill]` | the project memory; finished tasks' cases into it now |
| `/resume [n]` | the project's conversations, newest first; `n` continues one |
| `/model [id]`, `/thinking [low\|medium\|high\|max\|default]` | the model; how much it thinks (`reasoning_effort`) |
| `/compact [what to keep]` | summarize the conversation now (it happens by itself near 80% of the context) |
| `/new`, `/copy`, `/help`, `/quit` | a new conversation; the last answer to the clipboard; the commands and keys; quit, saving the memory first |

Your own commands: Markdown files in `~/.mlhs/commands/`, the format of
`src/mlhs/prompts/commands/` (front matter `description`, `argument-hint`, `case: required`;
`$@` or `${@:-default}` for the arguments). One with a built-in's name replaces it.

**Skills**: knowledge read when its subject comes up, not with every request. A folder with
`SKILL.md` (front matter `name`, `description`) and the files it refers to, in the project's
`sources/skills/<name>/` or in `~/.mlhs/skills/<name>/` (the project's wins). Only the descriptions go
into the prompt; the agent reads a skill with the `skill` tool. Candidates: how to read an OML
export, the PL/SQL conventions of a schema, how a group of services fits together.

## 4. The case file: staying on the question

`/investigate` and `/review` begin with the agent opening the case (`case_open`: the question, what
"done" means, the scope, the first hypotheses), which you confirm or correct before it digs. From
there:

- findings are recorded with `evidence`, each with its source (`path:line`, a commit, a ticket, a
  page, a file of `inbox/`); only those count as established;
- hypotheses with `hypothesis`: confirmed or rejected only with evidence for them;
- side questions with `park`: they go into the report instead of the run;
- data only the database has with `request_data`: you see the query and why, run it read-only, put
  the result into `inbox/` and name the file.

The case lives outside the conversation (`.context/state/cases/<task>.json`, shown as
`tasks/<task>/case.md`), and its short form goes at the end of every request: neither a long run nor
a compaction washes out the question. mlhs counts the tool calls: after `focus.checkpoint` calls
without new evidence the pinned form demands a check; at twice that you are asked (go on, report,
stop); at `focus.budget` it says to write the report, and you may give it 40 more; 20 past the budget
the run ends.

Before such a run ends, mlhs reads the report and checks its citations: each `path:line` exists with
those lines (`path:line @ branch` for another revision, through git), each Jira key was read by the
case's tools or named by the task. What doesn't hold goes back to the model (two rounds at most).
Then the critic: one request that sees only the question, "done", the evidence and the report, and
says whether the report answers that question; if only partly, the model gets its notes once. The
verdict is in the case file.

## 5. Tasks, inbox, sources, memory

The notes folder of a project (its layout is a contract: another tool may share it):

```
~/mlhs_workspace/<project>/
├── current-task.md      you: the current task
├── inbox/               you, for the agent: logs, dumps, query results of the current task
├── sources/             you, for the agent: what outlives tasks (exports, schema dumps, skills/)
├── docs/                the project's documentation (/document)
├── tasks/<id>/          a task's reports, case.md, task.md once it ended, inbox/ and inbox.md
└── .context/            AGENTS.md (rules), memory.md and memory/, progress.md, prompt.txt,
                         scratch/ (the agent's notes), archive/, sessions/ (mlhs's conversations), state/
```

`inbox/` belongs to the current task. `/task new` moves
its files to `tasks/<old id>/inbox/` with a list (`inbox.md`: name, size, SHA-256, and the queries you
ran for it), so each task starts with an empty `inbox/` and nothing needs clearing by hand. Nothing
is deleted unless you say so (`/inbox clean`, after a confirmation); the lists stay even then.

When a task ends its case is distilled into the project memory: one request turns it into the same
`memory.md` and topic files (the versions kept, `state.json` updated so a tool that compares it can
tell this write from a hand edit). What it keeps: facts about code with `path:line`, facts about data with the
date and the query that showed them, decisions with their ticket, rejected hypotheses and why, open
questions. So the raw files can go and the findings stay. A distill that fails waits: mlhs says so
at the start, `/memory distill` tries again. mlhs doesn't summarize whole sessions into memory;
its memory comes from cases.

## 6. What the model can do

| Tools | What |
|---|---|
| `read`, `ls`, `find`, `grep` | the project (paths relative to it) and its notes (absolute paths) |
| `git_repos`, `git_branches`, `git_log`, `git_diff`, `git_show`, `git_grep`, `git_blame` | every repository of the project; any branch, tag or commit read without a checkout; Jira keys in branch names |
| `jira_issue`, `jira_related`, `jira_search` | an issue with its comments and links; the whole tree around one (up to the epic and initiative, everything below, the epic's other issues, links for 2 steps, linked Confluence pages); JQL |
| `confluence_search`, `confluence_page` | pages by words or CQL; a page by id, URL or `SPACE:Title` |
| `web_search`, `web_fetch` | the public web, with your approval (§7) |
| `case_open`, `hypothesis`, `evidence`, `park`, `next_step`, `request_data` | the case file (§4) |
| `skill` | a skill's text and files |
| `write`, `edit` | only `tasks/`, `docs/` and `.context/scratch/` of the notes |

It can't run anything: no shell, no builds, no tests. Where running something would settle a
question it says what to run and what each outcome would mean.

## 7. Security

**Files.** Every path goes through one check (`src/mlhs/access.py`): reading inside the
project or its notes only, after resolving links (a link pointing out is refused); writing only into
`tasks/`, `docs/`, `.context/scratch/` of the notes, every folder on the way opened without following
links, the file written under a temporary name and renamed. `~/.mlhs` and the config file
are unreadable even inside a project.

**git** runs without a shell, from a fixed list of read-only subcommands, with everything a
repository's config or `.gitattributes` could make it run turned off (hooks, fsmonitor, external
diffs, textconv, pagers, signature checks, remotes). Revisions and paths from the model are checked.

**Jira and Confluence**: GET only, only to their REST API, the token added by mlhs; a redirect to
another site is refused, so the token can't follow it.

**The web**: GET only, public addresses only (a name resolving to localhost, a LAN, link-local, the
metadata address, CGNAT or ULA is refused); without a proxy the connection goes to the very address
that was checked. Jira's, Confluence's, `network.no_proxy` and `web.deny` hosts are never fetched.
You approve each search and each page (once, for its host this session, always); a URL that came word
for word from a search result, your message or a fetched page's links passes without asking: the
model didn't compose it, so it can't carry data out. Redirects are checked hop by hop. Without a
user (headless) only `web.trusted_hosts`, no search.

**Seatbelt** (macOS, `sandbox`): a second layer from the operating system, in case one of the checks
above has a bug. mlhs restarts itself under `sandbox-exec` with a profile made for the project
(`mlhs sandbox show` prints it):

- reading is denied except for the project, its notes, `~/.mlhs`, mlhs's own code, the Python
  mlhs runs on, git and rg, and the system's folders (`/System`, `/usr`, `/Library/Frameworks`,
  `/opt/homebrew`, the temporary folders…). Nothing else of your home folder is readable: not
  `~/.ssh`, not your other projects or their notes, not `~/Documents`, wherever sensitive files are.
  The names and sizes of files (stat) stay visible, their contents don't;
- writing only the project's notes, `~/.mlhs/logs`, `~/.mlhs/history`, `~/.mlhs/web-hosts.txt` and
  the temporary folders;
- no running a program from a folder it may write to.

The network isn't limited there (the web tools need the public web; their rules are mlhs's). git
reads neither your global nor the system's git config. `mlhs sandbox test` checks all of this on your
Mac, loads mlhs and reaches the router inside the sandbox; `sandbox: auto` uses Seatbelt only once
the test passed. When something is refused it lists what (from the system log): a folder there
that mlhs really needs goes into `sandbox_reads`. Apple calls `sandbox-exec` deprecated, but it works
on current macOS.

**What it doesn't protect against**: what the model reads goes to your router. A search
query and an approved URL leave the company: read them before approving.

## 8. Files

| Where | What |
|---|---|
| `~/.mlhs/config.yaml` | the config (0600) |
| `~/.mlhs/venv/` | the install |
| `~/.mlhs/commands/`, `~/.mlhs/skills/` | your own commands and skills |
| `~/.mlhs/history` | the input history |
| `~/.mlhs/logs/mlhs.log`, `trace.log` | warnings (rate limits, recoveries); the bridge's readable trace of every turn |
| `~/.mlhs/web-hosts.txt` | hosts you allowed "always" |
| `~/.mlhs/sandbox.sb`, `sandbox-ok` | the last Seatbelt profile; that the test passed |
| `<notes>/.context/sessions/` | conversations, one JSONL file each, written as they go |
| `<notes>/.context/state/cases/` | case files |

## 9. Troubleshooting

| What | Why, and what to do |
|---|---|
| `mlhs: … holds tokens but others can read it` | `chmod 600 ~/.mlhs/config.yaml` |
| `… is not under the projects folder` | start it in a project below `workspace.projects`, or `--notes <folder>` |
| `model error … Upstream connection error` | the router isn't reachable: `network.proxy`, `HTTPS_PROXY`, VPN; `~/.mlhs/logs/trace.log` |
| `CERTIFICATE_VERIFY_FAILED` | your company's CA isn't trusted: `mlhs init`, then its `.crt` file (or the folder with them) at the certificates question |
| `Jira is unreachable: its name … doesn't resolve` | VPN; the agent is told not to look for other ways |
| `web_fetch`: `… doesn't resolve` | behind a proxy the Mac may not resolve public names itself; then every page fails: tell the maintainer (a setting to trust the proxy's resolution is the fix) |
| `Seatbelt is available but not tested here yet` | `mlhs sandbox test`; `sandbox: off` stops the note |
| a check of `mlhs sandbox test` is BAD | it lists what Seatbelt refused: a folder mlhs needs goes into `sandbox_reads`; otherwise `sandbox: off` and send the list; mlhs's own checks still hold |
| `a memory update holds the lock` | another process updates the memory: try again in a moment |

## 10. Development

```bash
python3 -m venv /tmp/mlhs && /tmp/mlhs/bin/pip install -e ".[dev]"
/tmp/mlhs/bin/python -m pytest -q tests
```

The tests run against fake routers, Jira, Confluence and web servers, and real git repositories
(a hostile one among them), and the bridge's own suite; CI runs them on Linux and macOS
(`.github/workflows/test.yml`). The code:
`src/mlhs/` — `cli.py` (commands), `agent.py` (the loop), `model.py` and `bridge.py` (the model),
`access.py` (paths), `focus.py`, `case.py`, `check.py` (staying on the question), `tools/`,
`services/` (Jira, Confluence, web), `workspace/` (the notes), `ui/` (the REPL), `sandbox.py`.
