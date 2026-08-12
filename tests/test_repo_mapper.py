from pathlib import Path

import pytest

from tools.log_parser import extract_exceptions, parse
from tools.repo_mapper import (
    RegistryEntry,
    RegistryError,
    load_registry,
    map_frames_to_repos,
)

PROJECT_ROOT = Path(__file__).resolve().parent.parent
FIXTURE_LOG = PROJECT_ROOT / "fixtures" / "logs" / "app-2026-08-10.log"

REGISTRY = [
    RegistryEntry(
        prefix="com.acme.payments",
        repo="payments-service",
        remote_url="fixtures/remotes/payments-service.git",
        default_branch="main",
        language="java",
        owners=["team-payments"],
    ),
    RegistryEntry(
        prefix="com.acme.checkout.web",
        repo="checkout-web",
        remote_url="fixtures/remotes/checkout-web.git",
        default_branch="main",
        language="java",
        owners=["team-checkout"],
    ),
    RegistryEntry(
        prefix="com.acme.common",
        repo="common-lib",
        remote_url="fixtures/remotes/common-lib.git",
        default_branch="main",
        language="java",
        owners=["team-platform"],
    ),
]


def test_load_registry_from_repo_config():
    entries = load_registry()
    prefixes = {e.prefix for e in entries}
    assert "com.acme.payments" in prefixes
    assert "com.acme.checkout.web" in prefixes
    assert "com.acme.common" in prefixes


def test_load_registry_missing_file_raises(tmp_path):
    with pytest.raises(RegistryError):
        load_registry(tmp_path / "does-not-exist.yaml")


def test_map_frames_ranks_payments_service_first_on_fixture_log():
    events = parse(FIXTURE_LOG)
    clusters = extract_exceptions(events)
    result = map_frames_to_repos(clusters[0].frames, REGISTRY)

    assert result["repos"][0]["repo"] == "payments-service"
    assert result["repos"][0]["confidence"] > 0
    assert any(
        "CheckoutService.applyDiscount" in f for f in result["repos"][0]["justifying_frames"]
    )


def test_map_frames_surfaces_unmapped_third_party_frames():
    events = parse(FIXTURE_LOG)
    clusters = extract_exceptions(events)
    result = map_frames_to_repos(clusters[0].frames, REGISTRY)

    assert len(result["unmapped"]) > 0
    unmapped_classes = [f["cls"] for f in result["unmapped"]]
    assert any(c.startswith("org.springframework") for c in unmapped_classes)


def test_map_frames_respects_max_repos_cap():
    events = parse(FIXTURE_LOG)
    clusters = extract_exceptions(events)
    result = map_frames_to_repos(clusters[0].frames, REGISTRY, max_repos=1)
    assert len(result["repos"]) <= 1


def test_map_frames_longest_prefix_wins():
    from tools.log_parser import Frame

    frames = [
        Frame(
            raw="at com.acme.checkout.web.CartService.total(CartService.java:5)",
            kind="java",
            cls="com.acme.checkout.web.CartService",
            method="total",
            file="CartService.java",
            line=5,
        )
    ]
    result = map_frames_to_repos(frames, REGISTRY)
    assert result["repos"][0]["repo"] == "checkout-web"
    assert result["unmapped"] == []


def test_map_frames_all_unmapped_returns_empty_repo_list():
    from tools.log_parser import Frame

    frames = [Frame(raw="at com.thirdparty.Widget.render(Widget.java:1)", kind="java",
                     cls="com.thirdparty.Widget", method="render",
                     file="Widget.java", line=1)]
    result = map_frames_to_repos(frames, REGISTRY)
    assert result["repos"] == []
    assert len(result["unmapped"]) == 1
