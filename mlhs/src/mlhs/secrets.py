"""Tokens: the model's key, Jira's and Confluence's. They live in the config file: ~/.mlhs/config.yaml, readable only by you (0600, the folder 0700). mlhs refuses a
config with tokens that others can read.

The environment (MLHS_MODEL_KEY, MLHS_JIRA_TOKEN, MLHS_CONFLUENCE_TOKEN) wins over the file: that is
for the GitLab pipeline, where masked CI variables arrive as environment variables. On the Mac
nothing needs to be set there.

The agent never sees any of it: the tokens stay in mlhs's own requests, and ~/.mlhs is outside what
its tools may read (access.py also refuses it explicitly).
"""

from __future__ import annotations

import os

NAMES = {"model": "MLHS_MODEL_KEY", "jira": "MLHS_JIRA_TOKEN", "confluence": "MLHS_CONFLUENCE_TOKEN"}


def resolve(name: str, from_config: str = "", env: dict | None = None) -> tuple[str, str]:
    """(value, where it came from: env|config|"")."""
    env = os.environ if env is None else env
    if env.get(NAMES[name]):
        return env[NAMES[name]], "env"
    if from_config:
        return from_config, "config"
    return "", ""
