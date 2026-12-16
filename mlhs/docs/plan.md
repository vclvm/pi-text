# mlhs: where it stands

## Decisions

- Read-only: no shell, no command execution, writes only into the project's notes folder
  (`tasks/`, `docs/`, `.context/scratch/`). Investigations, designs, reviews, documentation.
- Python, installed into its own venv (`install.sh`), configured by questions (`mlhs init`), tokens
  in `~/.mlhs/config.yaml` (0600), environment variables only for CI.
- Self-contained: the text-to-tool bridge is part of it (`bridge.py`); it depends on no other tool.
  The notes folder's layout is its contract with anything else that reads it.
- Isolation by design (which tools exist, one path check), Seatbelt on macOS as the second layer.
- Staying on the question is the harness's job, not the model's: the case file pinned to every
  request, counted calls, checkpoints, a budget, a check of what the report cites, a critic.
- inbox/ belongs to a task; nothing is deleted unless the user confirms; findings go into the
  memory from the case when the task ends.
- The headless review (GitLab) comes last.

## Done

| Step | What |
|---|---|
| M1 | The loop, the bridge, read tools, the path check, a REPL, `mlhs ask` |
| M2 | Tasks, `/design /investigate /review /document`, the prompt log, the rules in the prompt |
| M3 | git (any revision, branches with Jira keys), Jira (the whole tree around an issue), Confluence |
| M4 | Sessions and `/resume`, compaction, `/model`, the status line, questions to the user |
| M5 | The case file, checkpoints, budget; inbox/ per task, `/inbox`, `sources/`; memory from cases |
| M5b | The report's citations checked, a fresh-context critic; `install.sh` |
| M5c | Hints while the agent works, skills, `/thinking`, `/compact [what to keep]` |
| M6 | The web: approvals, provenance, public addresses only, the connection pinned |
| M8 | Seatbelt (reading only what mlhs needs, writing only the notes), the guide |
| — | Self-contained (the bridge inside, `mlhs init` by questions) |

## Next

| Step | What |
|---|---|
| M5d | After the first real runs: `scope_expand`, sub-investigations, the thresholds (8 calls, 80 budget) tuned on what the traces show |
| M7 | Headless review of a merge request in GitLab: the diff and the Jira tree gathered first, budgets, `report.md` and `summary.json` as artifacts, a Docker image, a `.gitlab-ci.yml` example |

## Risks

- Long investigations with the router's model: compaction and the budgets need tuning on real tasks.
- `sandbox-exec` is deprecated by Apple; `mlhs sandbox test` tells whether it still works.
- The bridge's protocol depends on the model following it; the re-asks cover most slips.
