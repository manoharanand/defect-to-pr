import pytest

from tools.config import ConfigError, load


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch):
    for var in (
        "RESOLVER_MODE",
        "JIRA_BASE_URL",
        "JIRA_EMAIL",
        "JIRA_API_TOKEN",
        "GIT_PROVIDER",
        "GIT_API_BASE",
        "GIT_OWNER",
        "GITHUB_TOKEN",
        "WORKSPACE_DIR",
        "LOG_SOURCE_DIR",
    ):
        monkeypatch.delenv(var, raising=False)


def test_mock_mode_requires_nothing(monkeypatch):
    monkeypatch.setenv("RESOLVER_MODE", "mock")
    settings = load()
    assert settings.mode == "mock"
    assert settings.jira_api_token is None


def test_dry_run_mode_fails_without_jira_vars(monkeypatch):
    monkeypatch.setenv("RESOLVER_MODE", "dry-run")
    with pytest.raises(ConfigError) as exc_info:
        load()
    message = str(exc_info.value)
    assert "JIRA_BASE_URL" in message
    assert "JIRA_EMAIL" in message
    assert "JIRA_API_TOKEN" in message


def test_dry_run_mode_succeeds_with_jira_vars(monkeypatch):
    monkeypatch.setenv("RESOLVER_MODE", "dry-run")
    monkeypatch.setenv("JIRA_BASE_URL", "https://example.atlassian.net")
    monkeypatch.setenv("JIRA_EMAIL", "user@example.com")
    monkeypatch.setenv("JIRA_API_TOKEN", "dummy-token")
    settings = load()
    assert settings.mode == "dry-run"
    assert settings.jira_base_url == "https://example.atlassian.net"


def test_live_mode_fails_naming_every_missing_var(monkeypatch):
    monkeypatch.setenv("RESOLVER_MODE", "live")
    monkeypatch.setenv("JIRA_BASE_URL", "https://example.atlassian.net")
    with pytest.raises(ConfigError) as exc_info:
        load()
    message = str(exc_info.value)
    assert "JIRA_EMAIL" in message
    assert "JIRA_API_TOKEN" in message
    assert "GIT_PROVIDER" in message
    assert "GIT_API_BASE" in message
    assert "GIT_OWNER" in message
    assert "GITHUB_TOKEN" in message
    missing_list = message.split(":", 1)[1].split(",")[0] if ":" in message else message
    assert "JIRA_BASE_URL" not in missing_list


def test_invalid_mode_rejected(monkeypatch):
    monkeypatch.setenv("RESOLVER_MODE", "production")
    with pytest.raises(ConfigError):
        load()


def test_env_overrides_yaml(monkeypatch):
    monkeypatch.setenv("RESOLVER_MODE", "mock")
    monkeypatch.setenv("WORKSPACE_DIR", "/tmp/custom-workspace")
    settings = load()
    assert settings.workspace_dir == "/tmp/custom-workspace"
