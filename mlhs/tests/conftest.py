import pytest


@pytest.fixture(autouse=True)
def clean_environment(monkeypatch):
    """No test sees the developer's MLHS_* variables."""
    for name in ("MLHS_MODEL_KEY", "MLHS_JIRA_TOKEN", "MLHS_CONFLUENCE_TOKEN", "MLHS_CONFIG",
                 "MLHS_MODEL_URL", "MLHS_MODEL", "MLHS_JIRA_URL", "MLHS_CONFLUENCE_URL"):
        monkeypatch.delenv(name, raising=False)
