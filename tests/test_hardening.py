"""Phase 11 hardening: blast-radius denylist, per-defect lock, secret
scanner, structured audit log / --summary, idempotent re-run, and
BLOCKED.md on hard stops.
"""
import json
import subprocess
from pathlib import Path

import pytest

from tools.blast_radius import check as blast_radius_check
from tools.lockfile import DefectLock, LockHeldError
from tools.secrets import find_matches, scan_paths

PROJECT_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = PROJECT_ROOT / "scripts"


# --- blast-radius denylist ---------------------------------------------------


def test_denylist_blocks_pom_xml():
    violations = blast_radius_check(["src/main/pom.xml", "pom.xml"])
    assert {v["file"] for v in violations} == {"src/main/pom.xml", "pom.xml"}


def test_denylist_blocks_migrations_and_terraform():
    violations = blast_radius_check(
        ["db/migrations/0001_init.sql", "infra/main.tf", "src/App.java"]
    )
    violated_files = {v["file"] for v in violations}
    assert "db/migrations/0001_init.sql" in violated_files
    assert "infra/main.tf" in violated_files
    assert "src/App.java" not in violated_files


def test_denylist_blocks_ci_config_and_secrets_files():
    violations = blast_radius_check(
        [".github/workflows/deploy.yml", "config/.env", "certs/server.pem"]
    )
    assert len(violations) == 3


def test_allowlist_bypasses_denylist_for_named_files():
    violations = blast_radius_check(["pom.xml"], allowlist=["pom.xml"])
    assert violations == []


def test_denylist_clean_change_passes():
    violations = blast_radius_check(["src/main/java/com/acme/Foo.java", "README.md"])
    assert violations == []


def test_blast_radius_cli_exit_code(tmp_path):
    result = subprocess.run(
        ["python3", "-m", "tools.blast_radius", "--files", "pom.xml"],
        cwd=PROJECT_ROOT,
        capture_output=True,
        text=True,
    )
    assert result.returncode == 1
    result_allowed = subprocess.run(
        ["python3", "-m", "tools.blast_radius", "--files", "pom.xml", "--allow", "pom.xml"],
        cwd=PROJECT_ROOT,
        capture_output=True,
        text=True,
    )
    assert result_allowed.returncode == 0


# --- concurrency lock ---------------------------------------------------------


def test_lock_can_be_acquired_and_released(tmp_path):
    lock = DefectLock(tmp_path)
    lock.acquire()
    assert lock.path.exists()
    lock.release()


def test_second_lock_on_same_dir_raises_while_held(tmp_path):
    first = DefectLock(tmp_path).acquire()
    try:
        with pytest.raises(LockHeldError):
            DefectLock(tmp_path).acquire()
    finally:
        first.release()


def test_lock_available_again_after_release(tmp_path):
    first = DefectLock(tmp_path).acquire()
    first.release()
    second = DefectLock(tmp_path).acquire()
    second.release()


def test_lock_context_manager_releases_on_exit(tmp_path):
    with DefectLock(tmp_path):
        pass
    # lock should be free again
    with DefectLock(tmp_path):
        pass


def test_orchestrator_raises_when_lock_held(tmp_path, monkeypatch):
    from tools.orchestrator import OrchestratorError, run_defect

    monkeypatch.setenv("RESOLVER_MODE", "mock")
    monkeypatch.setenv("RUNS_DIR", str(tmp_path))
    monkeypatch.setenv("WORKSPACE_DIR", str(tmp_path / "workspace"))

    run_dir = tmp_path / "DEF-1234"
    held_lock = DefectLock(run_dir).acquire()
    try:
        with pytest.raises(OrchestratorError, match="lock"):
            run_defect("DEF-1234", mode="mock")
    finally:
        held_lock.release()


# --- secret scanner -----------------------------------------------------------


def test_find_matches_detects_github_pat():
    matches = find_matches("token=ghp_abcdefghijklmnopqrstuvwxyz0123456789")
    assert matches


def test_find_matches_clean_text_returns_empty():
    assert find_matches("just a normal log line about checkout") == []


def test_scan_paths_flags_dirty_file(tmp_path):
    dirty = tmp_path / "dirty.txt"
    dirty.write_text("leaked token ghp_abcdefghijklmnopqrstuvwxyz0123456789 here")
    clean = tmp_path / "clean.txt"
    clean.write_text("nothing to see here")

    results = scan_paths([tmp_path])
    assert str(dirty) in results
    assert str(clean) not in results


def test_scan_secrets_script_exits_zero_on_real_runs_dir():
    # runs/ in this repo should never contain committed secret-shaped strings
    runs_dir = PROJECT_ROOT / "runs"
    if not runs_dir.exists() or not any(runs_dir.iterdir()):
        pytest.skip("runs/ is empty in this environment, nothing to scan")
    result = subprocess.run(
        ["bash", str(SCRIPTS_DIR / "scan_secrets.sh"), str(runs_dir)],
        cwd=PROJECT_ROOT,
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stderr


def test_scan_secrets_script_fails_on_dirty_dir(tmp_path):
    (tmp_path / "leak.txt").write_text("ghp_abcdefghijklmnopqrstuvwxyz0123456789")
    result = subprocess.run(
        ["bash", str(SCRIPTS_DIR / "scan_secrets.sh"), str(tmp_path)],
        cwd=PROJECT_ROOT,
        capture_output=True,
        text=True,
    )
    assert result.returncode == 1


def test_pre_commit_hook_exists_and_is_executable():
    hook = SCRIPTS_DIR / "hooks" / "pre-commit"
    assert hook.exists()
    assert hook.stat().st_mode & 0o111  # some execute bit set


# --- structured audit log / --summary -----------------------------------------


def test_orchestrator_audit_log_is_json_lines(tmp_path, monkeypatch):
    from tools.orchestrator import run_defect

    monkeypatch.setenv("RESOLVER_MODE", "mock")
    monkeypatch.setenv("RUNS_DIR", str(tmp_path / "runs"))
    monkeypatch.setenv("WORKSPACE_DIR", str(tmp_path / "workspace"))
    monkeypatch.setenv("GIT_PROVIDER", "mock")

    run_defect("DEF-1234", mode="mock")
    audit_path = tmp_path / "runs" / "DEF-1234" / "audit.log"
    lines = audit_path.read_text().splitlines()
    assert len(lines) > 0
    for line in lines:
        entry = json.loads(line)  # must not raise
        assert "timestamp" in entry
        assert "event" in entry

    stage_entries = [json.loads(line) for line in lines if "stage" in json.loads(line)]
    assert any("duration_ms" in e for e in stage_entries)
    assert any(e.get("decision") == "sufficient" for e in stage_entries)
    assert any("confidence" in e for e in stage_entries)


def test_summary_reads_back_human_readable_timeline(tmp_path, monkeypatch):
    from tools.orchestrator import read_summary, run_defect

    monkeypatch.setenv("RESOLVER_MODE", "mock")
    monkeypatch.setenv("RUNS_DIR", str(tmp_path / "runs"))
    monkeypatch.setenv("WORKSPACE_DIR", str(tmp_path / "workspace"))
    monkeypatch.setenv("GIT_PROVIDER", "mock")

    run_defect("DEF-1234", mode="mock")
    summary = read_summary(tmp_path / "runs" / "DEF-1234")
    assert "ingest" in summary
    assert "pipeline_complete" in summary
    assert "stage=2" in summary


# --- idempotent re-run ---------------------------------------------------------


def test_rerun_reuses_branch_and_pr_without_duplicating(tmp_path, monkeypatch):
    from tools.orchestrator import run_defect

    monkeypatch.setenv("RESOLVER_MODE", "mock")
    monkeypatch.setenv("RUNS_DIR", str(tmp_path / "runs"))
    monkeypatch.setenv("WORKSPACE_DIR", str(tmp_path / "workspace"))
    monkeypatch.setenv("GIT_PROVIDER", "mock")
    monkeypatch.setenv("GIT_AUTHOR_NAME", "test-runner")
    monkeypatch.setenv("GIT_AUTHOR_EMAIL", "test-runner@defect-resolver.local")
    monkeypatch.setenv("GIT_COMMITTER_NAME", "test-runner")
    monkeypatch.setenv("GIT_COMMITTER_EMAIL", "test-runner@defect-resolver.local")

    first = run_defect("DEF-1234", mode="mock")
    second = run_defect("DEF-1234", mode="mock")

    assert first["branch"] == second["branch"]
    assert first["pr"]["url"] == second["pr"]["url"]

    branch_list = subprocess.run(
        ["git", "-C", str(tmp_path / "workspace" / "payments-service"), "branch", "--list", "bugfix/DEF-1234-*"],
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip().splitlines()
    assert len(branch_list) == 1

    audit_log = (tmp_path / "runs" / "DEF-1234" / "audit.log").read_text()
    assert audit_log.count('"event": "rerun_detected"') == 1


# --- BLOCKED.md on hard stop ---------------------------------------------------


def test_blocked_md_written_on_insufficient_ticket(tmp_path, monkeypatch):
    from tools.orchestrator import run_defect

    monkeypatch.setenv("RESOLVER_MODE", "mock")
    monkeypatch.setenv("RUNS_DIR", str(tmp_path / "runs"))
    monkeypatch.setenv("WORKSPACE_DIR", str(tmp_path / "workspace"))

    result = run_defect("DEF-9999", mode="mock")
    assert result["stopped_at"] == "guardrail"

    blocked = tmp_path / "runs" / "DEF-9999" / "BLOCKED.md"
    assert blocked.exists()
    content = blocked.read_text()
    assert "DEF-9999" in content
    assert "What a human needs to supply" in content
    assert "?" in content  # contains at least one of the generated questions
