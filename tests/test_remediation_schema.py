"""Validates the remediation-schema.json contract used in Stage 6 of the
defect-resolver skill: a well-formed plan passes, and specific defects
(bad enum, missing evidence, out-of-range confidence) are rejected with a
clear message rather than silently accepted.
"""
import json
from pathlib import Path

import jsonschema
import pytest

SCHEMA_PATH = (
    Path(__file__).resolve().parent.parent
    / ".claude"
    / "skills"
    / "defect-resolver"
    / "references"
    / "remediation-schema.json"
)


@pytest.fixture(scope="module")
def schema():
    return json.loads(SCHEMA_PATH.read_text())


@pytest.fixture
def valid_plan():
    return {
        "defect_id": "DEF-1234",
        "items": [
            {
                "item_id": "item-1",
                "title": "Guard against null promotion in applyDiscount",
                "repo": "payments-service",
                "file_path": "src/main/java/com/acme/payments/CheckoutService.java",
                "symbol": "CheckoutService.applyDiscount",
                "change_type": "fix",
                "rationale": "Legacy orders have no Promotion record; applyDiscount dereferences it unconditionally.",
                "evidence": [
                    {"type": "log_line", "value": 69, "detail": "NullPointerException"},
                    {"type": "kb_pattern_id", "value": "null-dereference-on-optional-field"},
                ],
                "proposed_change": "Return BigDecimal.ZERO when getPromotion() is null.",
                "test_to_add": "applyDiscount_returnsZero_whenNoPromotion",
                "confidence": 0.85,
                "risk": "low",
                "depends_on": [],
            }
        ],
    }


def test_valid_plan_passes(schema, valid_plan):
    jsonschema.validate(valid_plan, schema)


def test_rejects_invalid_change_type(schema, valid_plan):
    valid_plan["items"][0]["change_type"] = "rewrite-everything"
    with pytest.raises(jsonschema.ValidationError):
        jsonschema.validate(valid_plan, schema)


def test_rejects_missing_evidence(schema, valid_plan):
    del valid_plan["items"][0]["evidence"]
    with pytest.raises(jsonschema.ValidationError):
        jsonschema.validate(valid_plan, schema)


def test_rejects_empty_evidence_array(schema, valid_plan):
    valid_plan["items"][0]["evidence"] = []
    with pytest.raises(jsonschema.ValidationError):
        jsonschema.validate(valid_plan, schema)


def test_rejects_confidence_out_of_range(schema, valid_plan):
    valid_plan["items"][0]["confidence"] = 1.5
    with pytest.raises(jsonschema.ValidationError):
        jsonschema.validate(valid_plan, schema)


def test_rejects_invalid_risk(schema, valid_plan):
    valid_plan["items"][0]["risk"] = "extreme"
    with pytest.raises(jsonschema.ValidationError):
        jsonschema.validate(valid_plan, schema)


def test_rejects_empty_items(schema, valid_plan):
    valid_plan["items"] = []
    with pytest.raises(jsonschema.ValidationError):
        jsonschema.validate(valid_plan, schema)


def test_rejects_unknown_evidence_type(schema, valid_plan):
    valid_plan["items"][0]["evidence"].append({"type": "vibes", "value": "trust me"})
    with pytest.raises(jsonschema.ValidationError):
        jsonschema.validate(valid_plan, schema)
