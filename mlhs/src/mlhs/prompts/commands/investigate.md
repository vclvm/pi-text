---
description: Find a bug's cause or explain how something works, report in the task's folder
case: required
argument-hint: "[question; empty = the current task]"
---
Investigate: ${@:-the current task (the project section of your instructions)}.
If a current task is written down, it is the context of this question: keep to it.
The current task decides what to work on and how; where it says anything different from the
defaults below, the task wins. This command only sets the kind of work and the result expected.
If the task names Jira tickets (ABC-123) and the `jira_issue` tool is there, read them first, with
`linked: true` when the task points at related tickets: they are part of the task. Confluence pages
the task links: read them with `confluence_page`, if it is there.

You can't run anything: work from the code, its history (git tools, when there), the files in
`inbox/` (logs, dumps the user put there), Jira and Confluence. Where running something would
settle a question (a request, a test, a log query), say exactly what to run and what each outcome
would mean, and leave it to the user.

Work from evidence, not plausibility: every claim cites `file:line`, a log line, a commit or a
ticket. Mark clearly what you read and what is an inference.

- **A bug or wrong behaviour:** trace the data from the entry point to where it goes wrong, against
  what the logs in `inbox/` show. Find the root cause, not the first place that looks odd. Propose
  the smallest correct fix and the test that would pin it.
- **How or why something works:** start at the entry point (endpoint, listener, scheduler, main),
  follow the calls and the configuration that steers them. For "why is it built so", look at the
  history (commits, blame) and the tickets they name.

If three steps in a row brought no new facts, stop: say what is missing and what would find it.

Work through the case file (you open it first, the user confirms it): record every finding with
`evidence` (with its source) as soon as you have it, keep the hypotheses' status current with
`hypothesis`, and note side questions with `park` instead of following them. The case is pinned at
the end of every request: when it says CHECKPOINT or that the budget is used up, do what it says.

Write `<YYYY-MM-DD_HH-MM-SS>_<2-3-words>_investigation.md` in the current task's folder:
1. Answer in at most three lines
2. Evidence: the chain with `file:line`, log lines, commits
3. Root cause (for a bug) / how it works and why (for a question)
4. Proposed fix and test (for a bug)
5. What to run to confirm it, and what each result would mean
6. Hypotheses rejected, each with the evidence that rejected it
7. Open points: what is assumed, what could not be checked, the parked questions

Reply with the three-line answer and the full path of the file.
