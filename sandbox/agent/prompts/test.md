---
description: Test the current task's implementation, report in the project's notes
argument-hint: "[what to check]"
---
Test the implementation of the current task from `<project_notes>`. What to check, from the
user: ${@:-the task's acceptance criteria}.
The current task decides what to work on and how; where it says anything different from the
defaults below, the task wins. This command only sets the kind of work and the result expected.
If the task names Jira tickets (ABC-123) or says to take something from Jira, and the `jira_issue`
tool is there, read them first, with `linked: true` when the task points at related tickets: they
are part of the task. Confluence pages the task links: read them with `confluence_page`, if it is there.

Don't change the code under test. Run the tests that cover the change first, then a wider run if
it is cheap. If a test fails, find the cause from the evidence (output, code), not by guessing.

Write `<YYYY-MM-DD_HH-MM-SS>_<2-3-words>_test.md` in the current task's folder (`tasks/<id>/` of the notes folder, named in `<project_notes>`):
1. Scope chosen and why
2. Commands run
3. Results
4. Failure analysis (if any) and the smallest correct fix
5. Regression risk
6. Verdict

Reply with only: the verdict, what was run, and the full path of the report.
