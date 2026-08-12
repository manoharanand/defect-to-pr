"""Input-sufficiency guardrail: scores a normalized ticket 0-100 and, for
anything missing, generates a specific, answerable question rather than a
vague "please provide more details."
"""
from __future__ import annotations

import argparse
import json
import re
from dataclasses import dataclass
from typing import Any, Callable

from tools.config import load
from tools.jira_client import get_issue

ERROR_SIGNATURE_RE = re.compile(r"\b\w+(?:Exception|Error)\b")
STACK_TRACE_RE = re.compile(r"(?i)stack\s*trace")
REPRO_STEPS_RE = re.compile(r"(?i)steps?\s+to\s+reproduce|repro(?:duction)?\s+steps")
NUMBERED_LIST_RE = re.compile(r"(?m)^\s*\d+[.)]\s+\S")
FAILING_ID_RE = re.compile(r"\b[A-Z][A-Z0-9]{1,}-\d+\b")
DATE_RE = re.compile(r"\b\d{4}-\d{2}-\d{2}\b")
TIME_RE = re.compile(r"(?i)\b\d{1,2}:\d{2}\s*(am|pm|utc|gmt|z)?\b")
EXPECTED_RE = re.compile(r"(?i)\bexpected\b")
ACTUAL_RE = re.compile(r"(?i)\bactual\b")


@dataclass(frozen=True)
class Signal:
    field: str
    points: int
    why_it_matters: str
    question_to_ask: str
    check: Callable[[dict[str, Any], str], bool]


def _ticket_text(ticket: dict[str, Any]) -> str:
    parts = [ticket.get("summary", ""), ticket.get("description", "")]
    parts += [c.get("body", "") for c in ticket.get("comments", [])]
    return "\n".join(p for p in parts if p)


def _has_error_signature(ticket: dict[str, Any], text: str) -> bool:
    return bool(ERROR_SIGNATURE_RE.search(text) or STACK_TRACE_RE.search(text))


def _has_identifiable_component(ticket: dict[str, Any], text: str) -> bool:
    return bool(ticket.get("components"))


def _has_repro_or_failing_id(ticket: dict[str, Any], text: str) -> bool:
    return bool(
        REPRO_STEPS_RE.search(text) or NUMBERED_LIST_RE.search(text) or FAILING_ID_RE.search(text)
    )


def _has_environment_and_version(ticket: dict[str, Any], text: str) -> bool:
    return bool(ticket.get("environment")) and bool(ticket.get("affected_version"))


def _has_timestamp_or_window(ticket: dict[str, Any], text: str) -> bool:
    return bool(DATE_RE.search(text) or TIME_RE.search(text))


def _has_expected_vs_actual(ticket: dict[str, Any], text: str) -> bool:
    return bool(EXPECTED_RE.search(text) and ACTUAL_RE.search(text))


SIGNALS: list[Signal] = [
    Signal(
        field="error_signature",
        points=30,
        why_it_matters=(
            "Without the exact error message, exception type, or stack trace, root "
            "cause analysis has no concrete failure to trace back through the code."
        ),
        question_to_ask=(
            "Can you share the exact error message, exception type, or stack trace "
            "you're seeing (from logs, browser console, or a screenshot)?"
        ),
        check=_has_error_signature,
    ),
    Signal(
        field="affected_component",
        points=20,
        why_it_matters=(
            "Knowing which service or component is affected determines which "
            "repository, code owners, and logs to investigate."
        ),
        question_to_ask=(
            "Which service or component is this happening in (e.g. payments-service, "
            "checkout-web), or which page/API endpoint were you using?"
        ),
        check=_has_identifiable_component,
    ),
    Signal(
        field="reproduction_steps",
        points=20,
        why_it_matters=(
            "Reproduction steps or a specific failing request/order ID let this be "
            "correlated to concrete log lines instead of guessing at the failure path."
        ),
        question_to_ask=(
            "Can you provide step-by-step reproduction instructions, or a specific "
            "order/request ID that failed?"
        ),
        check=_has_repro_or_failing_id,
    ),
    Signal(
        field="environment_and_version",
        points=10,
        why_it_matters=(
            "Behavior can differ by environment or release version; without both, "
            "the investigation risks looking at the wrong deployed code."
        ),
        question_to_ask=(
            "Which environment (production, staging, etc.) and which version/release "
            "did this occur on?"
        ),
        check=_has_environment_and_version,
    ),
    Signal(
        field="timestamp_or_window",
        points=10,
        why_it_matters=(
            "A timestamp or approximate time window is required to pull and "
            "correlate the right slice of application logs."
        ),
        question_to_ask=(
            "Roughly when did this happen (date and time, with timezone), so the "
            "matching logs can be pulled?"
        ),
        check=_has_timestamp_or_window,
    ),
    Signal(
        field="expected_vs_actual",
        points=10,
        why_it_matters=(
            "Without a clear expected-vs-actual statement, it's ambiguous whether "
            "this is a bug, intentional behavior, or a misunderstanding."
        ),
        question_to_ask="What did you expect to happen, and what actually happened instead?",
        check=_has_expected_vs_actual,
    ),
]


def score_ticket(ticket: dict[str, Any], threshold: int = 70) -> dict[str, Any]:
    text = _ticket_text(ticket)

    score = 0
    missing = []
    for signal in SIGNALS:
        if signal.check(ticket, text):
            score += signal.points
        else:
            missing.append(
                {
                    "field": signal.field,
                    "why_it_matters": signal.why_it_matters,
                    "question_to_ask": signal.question_to_ask,
                }
            )

    if score >= threshold:
        verdict = "sufficient"
    elif score >= threshold // 2:
        verdict = "needs_context"
    else:
        verdict = "insufficient"

    return {"score": score, "verdict": verdict, "missing": missing}


def check_defect(defect_id: str) -> dict[str, Any]:
    settings = load()
    ticket = get_issue(defect_id, settings=settings)
    return score_ticket(ticket, threshold=settings.sufficiency_threshold)


def _cli() -> int:
    parser = argparse.ArgumentParser(description="Score a Jira ticket's sufficiency for RCA")
    parser.add_argument("--id", required=True, help="defect id, e.g. DEF-1234")
    args = parser.parse_args()

    result = check_defect(args.id)
    print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(_cli())
