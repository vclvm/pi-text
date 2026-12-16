---
description: Review what the current task names, or else the current branch, report in the task's folder
case: required
argument-hint: "[focus]"
---
Do the review the current task asks for (the project section of your instructions). Extra focus
from the user: ${@:-none}.
The current task decides what to work on and how; where it says anything different from the
defaults below, the task wins. This command only sets the kind of work and the result expected.
If the task names Jira tickets (ABC-123) and the `jira_issue` tool is there, read them first, with
`linked: true` when the task points at related tickets: they are part of the task. Confluence pages
the task links: read them with `confluence_page`, if it is there.

What to review is what the task names: a branch against another, a range of commits, a module, a
set of files. Only if the task names nothing: the work of the current branch against the
repository's default branch, from their merge base.

You can't build or run tests: review by reading. Look for: correctness, the task's acceptance
criteria, fit with the architecture and its layers, error handling and validation, API and
persistence compatibility, concurrency, test quality (does a test really check the behaviour, is it
isolated), regression risk. Skip cosmetic remarks unless they matter for correctness or
maintainability.

Work through the case file (you open it first, the user confirms it): record every finding with
`evidence` (with its source) as soon as you have it, keep the hypotheses' status current with
`hypothesis`, and note side questions with `park` instead of following them. The case is pinned at
the end of every request: when it says CHECKPOINT or that the budget is used up, do what it says.

Write `<YYYY-MM-DD_HH-MM-SS>_<2-3-words>_review.md` in the current task's folder:
1. Context, before any finding:
   - What was compared: the refs or paths, the merge base, the commits
   - What the task asks: the goal and acceptance criteria, from the task and the Jira tickets it names
   - What the changes do: by area, in a few lines
   - What was verified by reading, and what only running could verify (tests, build)
2. Findings by severity (critical, major, minor); each: problem, why it matters, file:line, fix
3. Risks you could not verify
4. What looks right

Reply with only: the verdict, the number of critical findings, and the full path of the file.
