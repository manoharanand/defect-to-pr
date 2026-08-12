import json

import pytest

from tools.kb_retriever import (
    PatternParseError,
    build_index,
    load_patterns,
    retrieve,
)

NPE_LOG = """
2026-08-10T09:12:03Z ERROR [http-nio-8080-exec-3] c.a.p.CheckoutService - applyDiscount failed
java.lang.NullPointerException: Cannot invoke "Promotion.getDiscountAmount()" because the return value of "Order.getPromotion()" is null
	at com.acme.payments.CheckoutService.applyDiscount(CheckoutService.java:142)
	at com.acme.payments.CheckoutController.checkout(CheckoutController.java:58)
"""

IRRELEVANT_LOG = """
2026-08-10T09:12:03Z INFO [scheduler-1] c.a.reports.NightlyReportJob - report generated successfully
2026-08-10T09:12:04Z INFO [scheduler-1] c.a.reports.NightlyReportJob - uploaded to s3://reports/2026-08-10.csv
"""


@pytest.fixture(scope="module", autouse=True)
def _built_index(tmp_path_factory):
    build_index()


def test_load_patterns_parses_all_eight():
    patterns = load_patterns()
    assert len(patterns) == 8
    ids = {p.id for p in patterns}
    assert "null-dereference-on-optional-field" in ids
    assert "retry-storm-without-backoff" in ids


def test_load_patterns_requires_frontmatter(tmp_path):
    bad_dir = tmp_path / "patterns"
    bad_dir.mkdir()
    (bad_dir / "broken.md").write_text("no frontmatter here")
    with pytest.raises(PatternParseError):
        load_patterns(bad_dir)


def test_build_index_writes_valid_json():
    from tools.kb_retriever import INDEX_PATH

    index = build_index()
    on_disk = json.loads(INDEX_PATH.read_text())
    assert index == on_disk
    assert all("id" in entry for entry in on_disk)


def test_retrieve_matches_npe_pattern_on_stack_trace():
    results = retrieve(log_excerpt=NPE_LOG, ticket_text="NPE on checkout")
    assert len(results) > 0
    assert results[0]["pattern_id"] == "null-dereference-on-optional-field"
    assert results[0]["matched_signatures"]


def test_retrieve_returns_empty_for_irrelevant_input():
    results = retrieve(log_excerpt=IRRELEVANT_LOG, ticket_text="nightly report job ran fine")
    assert results == []


def test_retrieve_respects_top_k():
    results = retrieve(log_excerpt=NPE_LOG, ticket_text="null pointer exception checkout", top_k=1)
    assert len(results) <= 1


def test_retrieve_missing_index_raises(tmp_path):
    missing = tmp_path / "index.json"
    with pytest.raises(PatternParseError):
        retrieve("some log", "some text", index_path=missing)
