import pytest

from tools.secrets import SecretNotFoundError, get_secret, redact


def test_get_secret_returns_value(monkeypatch):
    monkeypatch.setenv("GITHUB_TOKEN", "ghp_abcdef1234567890abcdef1234567890abcd")
    assert get_secret("GITHUB_TOKEN") == "ghp_abcdef1234567890abcdef1234567890abcd"


def test_get_secret_raises_when_missing(monkeypatch):
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)
    with pytest.raises(SecretNotFoundError):
        get_secret("GITHUB_TOKEN")


def test_redact_github_pat():
    text = "using token ghp_abcdefghijklmnopqrstuvwxyz0123456789 in request"
    out = redact(text)
    assert "ghp_" not in out
    assert "[REDACTED]" in out


def test_redact_github_fine_grained_pat():
    text = "token=github_pat_11ABCDEFG0123456789012345678901234567890abcdefghijklmnop"
    out = redact(text)
    assert "github_pat_" not in out


def test_redact_jwt():
    jwt = "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.dozjgNryP4J3jVmNHl0w5N_XgL0n3I9PlFUP0THsR8U"
    out = redact(f"Authorization: Bearer {jwt}")
    assert jwt not in out


def test_redact_basic_auth_header():
    out = redact("Authorization: Basic dXNlcjpwYXNzd29yZA==")
    assert "dXNlcjpwYXNzd29yZA==" not in out


def test_redact_scrubs_currently_loaded_env_secret(monkeypatch):
    monkeypatch.setenv("JIRA_API_TOKEN", "super-secret-value-not-token-shaped")
    out = redact("the jira token is super-secret-value-not-token-shaped, keep it safe")
    assert "super-secret-value-not-token-shaped" not in out
    assert "[REDACTED:JIRA_API_TOKEN]" in out


def test_redact_leaves_ordinary_text_alone():
    text = "the checkout service raised a null pointer exception on line 42"
    assert redact(text) == text


def test_redact_empty_string():
    assert redact("") == ""
