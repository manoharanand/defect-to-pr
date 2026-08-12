import pytest

from tools.jira_client import get_issue
from tools.sufficiency_check import score_ticket


@pytest.fixture(autouse=True)
def _mock_mode(monkeypatch):
    monkeypatch.setenv("RESOLVER_MODE", "mock")


def test_def_1234_is_sufficient():
    ticket = get_issue("DEF-1234")
    result = score_ticket(ticket, threshold=70)
    assert result["verdict"] == "sufficient"
    assert result["score"] >= 70


def test_def_9999_is_insufficient_with_targeted_questions():
    ticket = get_issue("DEF-9999")
    result = score_ticket(ticket, threshold=70)
    assert result["verdict"] == "insufficient"
    assert len(result["missing"]) >= 3
    for item in result["missing"]:
        assert item["field"]
        assert item["why_it_matters"]
        assert "?" in item["question_to_ask"]
        assert "more details" not in item["question_to_ask"].lower()


def test_missing_questions_are_specific_not_generic():
    ticket = get_issue("DEF-9999")
    result = score_ticket(ticket, threshold=70)
    questions = " ".join(item["question_to_ask"] for item in result["missing"])
    # each question should reference something concrete to answer, not just "please clarify"
    assert "timezone" in questions.lower() or "when did this happen" in questions.lower()
    assert "environment" in questions.lower()


def test_score_ticket_missing_environment_only():
    ticket = {
        "summary": "NullPointerException in CheckoutService",
        "description": (
            "Steps to reproduce: 1. do X. Expected: works. Actual: NullPointerException "
            "thrown around 2026-08-10 09:12."
        ),
        "components": ["payments-service"],
        "environment": "",
        "affected_version": "",
        "comments": [],
    }
    result = score_ticket(ticket, threshold=70)
    fields_missing = {m["field"] for m in result["missing"]}
    assert fields_missing == {"environment_and_version"}
    assert result["score"] == 90


def test_verdict_boundaries():
    assert score_ticket({"summary": "", "description": "", "components": [], "comments": []})[
        "verdict"
    ] == "insufficient"
