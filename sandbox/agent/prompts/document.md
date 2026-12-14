---
description: Write or update the technical documentation of services, from the code, Jira and Confluence, into docs/ of the project's notes
argument-hint: "[services, a flow or a topic]"
---
Document what the user names: ${@:-what the current task says to document; if it says nothing, every service in the "## Services" part of the project's rules, or else the project itself}.
Use the current task from `<project_notes>` too: it may name the services, the audience, the depth,
tickets and pages. Where the task says anything different from the defaults below, the task wins.
This command only sets the kind of work and the result expected.

Don't change any file of the repository. Write in English only, whatever the language of the
sources. The documentation lasts longer than a task: it goes into `docs/` of the notes folder
(named in `<project_notes>`), and a later `/document` updates it instead of writing it again.

## Sources, and which one to believe

- The code says how things work now: entry points, APIs, messages, data, configuration, the flow
  through the classes. Read it; don't guess from names.
- Jira (`jira_issue`, with `linked: true` for an epic or a story with sub-tasks) and Confluence
  (`confluence_search`, then `confluence_page`) say why it is so, how it was meant, and the business
  words. Read the tickets and pages the task names, and search Confluence for each service and each
  term you can't explain from the code. These tools exist only when Jira and Confluence are
  configured; without them, say so in the report and work from the code.
- What the project's memory and the earlier tasks' reports (`tasks/`) say is a lead to check, not a
  source.
- When sources disagree (a page describes one flow, the code does another), don't smooth it over:
  write both under "Discrepancies", and say which one the code confirms.
- Every statement of fact carries its source in brackets: `[code: path/File.java:120]`,
  `[jira: ABC-123]`, `[confluence: <page title> (<id>)]`. A statement you can't back goes under
  "Open questions", not into the text.

## How to work (it is long: in steps, with the plan on disk)

1. Inventory first. Write a plan with checkboxes to `.context/scratch/document.md` in the notes
   folder: the services or topic, for each its folder, entry points (controllers, listeners,
   schedulers), APIs and events, data stores, the tickets and pages found. Tick items off as you
   go; if the session ends, the next `/document` continues from there.
2. One service at a time, one section per edit: create its file with all headings first, then fill
   each section. Never write a whole file in one reply.
3. Then what crosses services: the flows between them and the shared glossary.
4. Last, check: every `[code: …]` path exists, every term in the text is in the glossary, the index
   lists every file.

## What goes where

- `docs/index.md`: what is documented, one line per file, and when it was last updated.
- `docs/glossary.md`: the business and technical terms, one entry each: the term, what it means in
  one or two sentences, where it is used in the code (class, field, table), its source; synonyms
  and the names other systems use for it.
- `docs/services/<service>.md`, with these sections:
  1. Purpose and business domain: what it is for, for whom, which part of the business process
  2. Terms: the ones this service uses, linking to the glossary
  3. Flows: each main use case step by step, as the code runs it (Mermaid `sequenceDiagram` or
     `flowchart` where it helps), with the classes and messages involved
  4. Interfaces: REST endpoints, events and queues it consumes and produces, other services it
     calls; with their contracts (fields, status codes, error cases)
  5. Data: what it stores where, the main entities and their states
  6. Implementation: modules, key classes and their roles, configuration and feature flags,
     scheduled jobs, how errors and retries are handled
  7. Dependencies and operation: what it needs to run, what breaks when a dependency is down
  8. Discrepancies: where Jira, Confluence or the memory say something the code doesn't
  9. Open questions: what couldn't be confirmed, and who or what could answer it
- `docs/flows/<flow>.md`: a flow that crosses services, end to end, with each service's part
  linking to its file.

When a file exists already, update it: keep what is still true, change what the code now says
otherwise, and add an "Updated <YYYY-MM-DD>: …" line at its end.

Finally write `<YYYY-MM-DD_HH-MM-SS>_<2-3-words>_document.md` in the current task's folder
(`tasks/<id>/` of the notes folder): what was documented, the files written or updated, the sources
read, the discrepancies and open questions found.

Reply with only: what was documented, the most important discrepancies or open questions, and the
full path of `docs/index.md`.
