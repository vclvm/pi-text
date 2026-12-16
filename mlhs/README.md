# mlhs

A read-only agent harness for investigations, designs, reviews and documentation. It reads the
project, its git history, Jira, Confluence and the public web, and writes only into the project's
notes folder, outside the repository. No shell, no changes to the repository. It keeps the agent on
the question with a case file, checkpoints, a budget, a check of what the report cites and a critic.

The guide: [docs/guide.md](docs/guide.md). Where it stands: [docs/plan.md](docs/plan.md).

```bash
./install.sh                 # ~/.mlhs/venv; the mlhs command in ~/.local/bin
mlhs init                    # the settings by questions: router, models, folders, Jira, Confluence
mlhs config show             # what it will use
cd ~/Projects/<project>
mlhs sandbox test            # Seatbelt on macOS
mlhs                         # /help lists the commands
```

Tests: `pip install -e ".[dev]" && python -m pytest -q tests`.
