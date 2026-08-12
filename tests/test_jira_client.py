import pytest

from tools.jira_client import JiraClientError, get_issue, normalize_issue


@pytest.fixture(autouse=True)
def _mock_mode(monkeypatch):
    monkeypatch.setenv("RESOLVER_MODE", "mock")


def test_get_issue_def_1234_normalized_shape():
    issue = get_issue("DEF-1234")
    assert issue["id"] == "DEF-1234"
    assert "NullPointerException" in issue["summary"]
    assert issue["components"] == ["payments-service"]
    assert issue["affected_version"] == "2026.07.2"
    assert len(issue["comments"]) == 2
    assert issue["attachments"][0]["filename"] == "app-2026-08-10.log"
    assert issue["reporter"]["displayName"] == "Priya Natarajan"


def test_get_issue_def_9999_thin_ticket():
    issue = get_issue("DEF-9999")
    assert issue["summary"] == "payment fails sometimes"
    assert issue["description"] == ""
    assert issue["components"] == []
    assert issue["attachments"] == []


def test_get_issue_missing_fixture_raises():
    with pytest.raises(JiraClientError):
        get_issue("DEF-DOES-NOT-EXIST")


def test_normalize_issue_handles_adf_description():
    raw = {
        "key": "DEF-1",
        "fields": {
            "summary": "s",
            "description": {
                "type": "doc",
                "content": [
                    {
                        "type": "paragraph",
                        "content": [{"type": "text", "text": "hello world"}],
                    }
                ],
            },
        },
    }
    issue = normalize_issue(raw)
    assert issue["description"] == "hello world"
