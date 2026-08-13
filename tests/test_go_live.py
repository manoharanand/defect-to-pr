"""Phase 12: --defect-dry-run always stubs the PR step regardless of what
GIT_PROVIDER/mode would otherwise imply, so a live run can be previewed
safely before actually promoting.
"""
from pathlib import Path

from tools.orchestrator import run_defect


def test_defect_dry_run_includes_stubbed_request(tmp_path, monkeypatch):
    monkeypatch.setenv("RESOLVER_MODE", "mock")
    monkeypatch.setenv("RUNS_DIR", str(tmp_path / "runs"))
    monkeypatch.setenv("WORKSPACE_DIR", str(tmp_path / "workspace"))
    monkeypatch.setenv("GIT_PROVIDER", "mock")

    result = run_defect("DEF-1234", mode="mock", defect_dry_run=True)

    assert result["pr"]["skipped"] is False
    assert "stubbed_request" in result["pr"]
    assert result["pr"]["stubbed_request"]["head"] == result["branch"]
    assert result["pr"]["stubbed_request"]["base"] == "main"


def test_defect_dry_run_forces_mock_even_if_git_provider_says_github(tmp_path, monkeypatch):
    # Even with GIT_PROVIDER=github set in the environment (as it would be
    # for a real live run), --defect-dry-run must still stub the PR call --
    # it must never reach out to api.github.com.
    monkeypatch.setenv("RESOLVER_MODE", "mock")
    monkeypatch.setenv("RUNS_DIR", str(tmp_path / "runs"))
    monkeypatch.setenv("WORKSPACE_DIR", str(tmp_path / "workspace"))
    monkeypatch.setenv("GIT_PROVIDER", "github")

    result = run_defect("DEF-1234", mode="mock", defect_dry_run=True)

    assert result["pr"]["url"].startswith("https://mock.git.local/")
    pr_request_path = Path(tmp_path / "runs" / "DEF-1234" / "pr-request.json")
    assert pr_request_path.exists()


def test_defect_dry_run_audit_entry_present(tmp_path, monkeypatch):
    monkeypatch.setenv("RESOLVER_MODE", "mock")
    monkeypatch.setenv("RUNS_DIR", str(tmp_path / "runs"))
    monkeypatch.setenv("WORKSPACE_DIR", str(tmp_path / "workspace"))
    monkeypatch.setenv("GIT_PROVIDER", "mock")

    run_defect("DEF-1234", mode="mock", defect_dry_run=True)
    audit_log = (tmp_path / "runs" / "DEF-1234" / "audit.log").read_text()
    assert '"event": "defect_dry_run"' in audit_log


def test_without_defect_dry_run_no_stubbed_request_key(tmp_path, monkeypatch):
    monkeypatch.setenv("RESOLVER_MODE", "mock")
    monkeypatch.setenv("RUNS_DIR", str(tmp_path / "runs"))
    monkeypatch.setenv("WORKSPACE_DIR", str(tmp_path / "workspace"))
    monkeypatch.setenv("GIT_PROVIDER", "mock")

    result = run_defect("DEF-1234", mode="mock", defect_dry_run=False)
    assert "stubbed_request" not in result["pr"]
