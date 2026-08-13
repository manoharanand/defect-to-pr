"""End-to-end regression test for the deterministic orchestrator: runs the
full headless pipeline (Stages 1-7, 10) against DEF-1234 in mock mode and
checks the resulting runs/DEF-1234/ artifact set without any model in the
loop.
"""
import json
import re
import shutil
from pathlib import Path

import jsonschema
import pytest

from tools.orchestrator import run_defect

PROJECT_ROOT = Path(__file__).resolve().parent.parent
RUN_DIR = PROJECT_ROOT / "runs" / "DEF-1234"
WORKSPACE_DIR = PROJECT_ROOT / "workspace" / "payments-service"
SCHEMA_PATH = (
    PROJECT_ROOT / ".claude" / "skills" / "defect-resolver" / "references" / "remediation-schema.json"
)

SECRET_SHAPED_RE = re.compile(
    r"ghp_[A-Za-z0-9]{36,}|github_pat_[A-Za-z0-9_]{20,}|ATATT3[A-Za-z0-9_=\-]{20,}"
)


@pytest.fixture(scope="module", autouse=True)
def _run_once():
    shutil.rmtree(RUN_DIR, ignore_errors=True)
    shutil.rmtree(WORKSPACE_DIR, ignore_errors=True)
    result = run_defect("DEF-1234", mode="mock")
    yield result
    shutil.rmtree(RUN_DIR, ignore_errors=True)
    shutil.rmtree(WORKSPACE_DIR, ignore_errors=True)


def test_orchestrator_did_not_stop_at_guardrail(_run_once):
    assert _run_once["stopped_at"] is None
    assert _run_once["sufficiency"]["verdict"] == "sufficient"


def test_all_expected_artifacts_exist():
    expected = [
        "ticket.json",
        "log-analysis.json",
        "kb-matches.json",
        "rca.json",
        "remediation.json",
        "pr-request.json",
        "audit.log",
    ]
    for name in expected:
        assert (RUN_DIR / name).exists(), f"missing artifact: {name}"


def test_remediation_json_validates_against_schema():
    schema = json.loads(SCHEMA_PATH.read_text())
    remediation = json.loads((RUN_DIR / "remediation.json").read_text())
    jsonschema.validate(remediation, schema)


def test_every_remediation_item_has_at_least_one_evidence_pointer():
    remediation = json.loads((RUN_DIR / "remediation.json").read_text())
    assert len(remediation["items"]) >= 1
    for item in remediation["items"]:
        assert len(item["evidence"]) >= 1
        for pointer in item["evidence"]:
            assert pointer["type"] in ("log_line", "ticket_field", "kb_pattern_id")


def test_branch_matches_bugfix_prefix(_run_once):
    assert _run_once["branch"] is not None
    assert _run_once["branch"].startswith("bugfix/DEF-1234-")


def test_pr_request_targets_correct_base_branch():
    pr_request = json.loads((RUN_DIR / "pr-request.json").read_text())
    assert pr_request["base"] == "main"
    assert pr_request["head"].startswith("bugfix/DEF-1234-")
    assert pr_request["head"] != pr_request["base"]


def test_audit_log_contains_no_secret_shaped_strings():
    audit_text = (RUN_DIR / "audit.log").read_text()
    assert not SECRET_SHAPED_RE.search(audit_text)


def test_no_run_artifact_contains_secret_shaped_strings():
    for path in RUN_DIR.glob("*"):
        if path.is_file():
            text = path.read_text(errors="ignore")
            assert not SECRET_SHAPED_RE.search(text), f"secret-shaped string found in {path.name}"


def test_rca_json_cites_evidence():
    rca = json.loads((RUN_DIR / "rca.json").read_text())
    assert rca["defect_id"] == "DEF-1234"
    assert rca["confidence"] > 0
    # every timeline entry must cite a concrete log line
    for entry in rca["timeline"]:
        assert entry["evidence"].startswith("log:")
