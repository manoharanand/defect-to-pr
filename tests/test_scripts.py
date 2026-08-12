"""Exercises the shell execution layer end-to-end: clone -> branch -> commit
-> mock PR -> cleanup, plus the guardrails (max-files, dirty HEAD, path
safety). Runs against the real fixtures/remotes/ bare repos, isolated into a
tmp workspace/runs dir per test.
"""
import json
import subprocess
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = PROJECT_ROOT / "scripts"
PAYMENTS_REMOTE = PROJECT_ROOT / "fixtures" / "remotes" / "payments-service.git"


def run_script(name: str, args: list[str], env: dict[str, str], check: bool = True):
    return subprocess.run(
        ["bash", str(SCRIPTS_DIR / name), *args],
        cwd=PROJECT_ROOT,
        env=env,
        capture_output=True,
        text=True,
        check=check,
    )


@pytest.fixture
def env(tmp_path):
    workspace = tmp_path / "workspace"
    runs = tmp_path / "runs"
    workspace.mkdir()
    runs.mkdir()
    return {
        "PATH": "/usr/bin:/bin:/usr/local/bin",
        "RESOLVER_MODE": "mock",
        "GIT_PROVIDER": "mock",
        "WORKSPACE_DIR": str(workspace),
        "RUNS_DIR": str(runs),
        # Isolated env has no ~/.gitconfig -- supply identity explicitly so
        # `git commit` doesn't depend on the host's global git config.
        "GIT_AUTHOR_NAME": "test-runner",
        "GIT_AUTHOR_EMAIL": "test-runner@defect-resolver.local",
        "GIT_COMMITTER_NAME": "test-runner",
        "GIT_COMMITTER_EMAIL": "test-runner@defect-resolver.local",
    }


def test_preflight_passes_in_mock_mode(env):
    result = run_script("preflight.sh", [], env)
    assert "preflight checks passed" in result.stderr
    assert "git installed" in result.stdout


def test_clone_is_idempotent(env):
    first = run_script(
        "clone_repo.sh", ["--repo", "payments-service", "--url", str(PAYMENTS_REMOTE)], env
    )
    target = Path(first.stdout.strip())
    assert (target / ".git").is_dir()

    second = run_script(
        "clone_repo.sh", ["--repo", "payments-service", "--url", str(PAYMENTS_REMOTE)], env
    )
    assert "refreshed" in second.stderr
    assert (target / ".git").is_dir()


def test_full_pipeline_clone_branch_commit_mock_pr(env):
    run_script("clone_repo.sh", ["--repo", "payments-service", "--url", str(PAYMENTS_REMOTE)], env)

    branch_result = run_script(
        "create_branch.sh",
        ["--repo", "payments-service", "--defect", "DEF-1234", "--slug", "npe in apply discount"],
        env,
    )
    branch_name = branch_result.stdout.strip()
    assert branch_name == "bugfix/DEF-1234-npe-in-apply-discount"

    workspace = Path(env["WORKSPACE_DIR"]) / "payments-service"
    target_file = workspace / "README.md"
    target_file.write_text(target_file.read_text() + "\nfix note\n")

    run_script(
        "commit_push.sh",
        ["--repo", "payments-service", "--defect", "DEF-1234", "--message", "fix the NPE"],
        env,
    )

    log = subprocess.run(
        ["git", "-C", str(workspace), "log", "-1", "--pretty=%s"],
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()
    assert log == "[DEF-1234] fix the NPE"

    body_file = Path(env["RUNS_DIR"]) / "DEF-1234" / "pr-body.md"
    body_file.parent.mkdir(parents=True, exist_ok=True)
    body_file.write_text("Fixes the NPE.")

    pr_result = run_script(
        "create_pr.sh",
        [
            "--repo", "payments-service",
            "--defect", "DEF-1234",
            "--head", branch_name,
            "--base", "main",
            "--title", "[DEF-1234] fix",
            "--body-file", str(body_file),
        ],
        env,
    )
    pr_url = pr_result.stdout.strip()
    assert pr_url.startswith("https://mock.git.local/")

    pr_request = json.loads((Path(env["RUNS_DIR"]) / "DEF-1234" / "pr-request.json").read_text())
    assert pr_request["head"] == branch_name
    assert pr_request["base"] == "main"

    audit_log = (Path(env["RUNS_DIR"]) / "DEF-1234" / "audit.log").read_text()
    assert "create_branch" in audit_log
    assert "commit_push" in audit_log
    assert "create_pr" in audit_log

    cleanup_result = run_script("cleanup.sh", ["--defect", "DEF-1234"], env)
    assert not workspace.exists()
    assert "removed" in cleanup_result.stderr


def test_commit_push_refuses_dirty_diff_over_max_files(env):
    run_script("clone_repo.sh", ["--repo", "payments-service", "--url", str(PAYMENTS_REMOTE)], env)
    run_script(
        "create_branch.sh",
        ["--repo", "payments-service", "--defect", "DEF-2001", "--slug", "too many"],
        env,
    )
    workspace = Path(env["WORKSPACE_DIR"]) / "payments-service"
    model_dir = workspace / "src/main/java/com/acme/payments/model"
    for f in model_dir.glob("*.java"):
        f.write_text(f.read_text() + "\n// touch\n")

    result = run_script(
        "commit_push.sh",
        [
            "--repo", "payments-service",
            "--defect", "DEF-2001",
            "--message", "too many files",
            "--max-files", "2",
        ],
        env,
        check=False,
    )
    assert result.returncode != 0
    assert "exceeding max_files_changed" in result.stderr

    status = subprocess.run(
        ["git", "-C", str(workspace), "diff", "--cached", "--name-only"],
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    assert status.strip() == "", "guardrail should unstage the rejected diff"


def test_create_branch_refuses_dirty_head(env):
    run_script("clone_repo.sh", ["--repo", "payments-service", "--url", str(PAYMENTS_REMOTE)], env)
    workspace = Path(env["WORKSPACE_DIR"]) / "payments-service"
    (workspace / "README.md").write_text("dirty\n")

    result = run_script(
        "create_branch.sh",
        ["--repo", "payments-service", "--defect", "DEF-2002", "--slug", "dirty"],
        env,
        check=False,
    )
    assert result.returncode != 0
    assert "dirty" in result.stderr.lower()


def test_cleanup_keep_branch_preserves_clone(env):
    run_script("clone_repo.sh", ["--repo", "payments-service", "--url", str(PAYMENTS_REMOTE)], env)
    run_script(
        "create_branch.sh",
        ["--repo", "payments-service", "--defect", "DEF-2003", "--slug", "keep me"],
        env,
    )
    result = run_script("cleanup.sh", ["--defect", "DEF-2003", "--keep-branch"], env)
    assert "keeping" in result.stderr
    workspace = Path(env["WORKSPACE_DIR"]) / "payments-service"
    assert (workspace / ".git").is_dir()


def test_unsafe_repo_name_rejected(env):
    result = run_script(
        "clone_repo.sh", ["--repo", "../../etc", "--url", str(PAYMENTS_REMOTE)], env, check=False
    )
    assert result.returncode != 0
    assert "unsafe" in result.stderr.lower()


def test_never_pushes_to_main_via_create_pr(env):
    body_file = Path(env["RUNS_DIR"]) / "note.md"
    body_file.write_text("body")
    result = run_script(
        "create_pr.sh",
        [
            "--repo", "payments-service",
            "--defect", "DEF-2004",
            "--head", "main",
            "--base", "main",
            "--title", "bad",
            "--body-file", str(body_file),
        ],
        env,
        check=False,
    )
    assert result.returncode != 0
