"""Deterministic, non-agent pipeline runner.

Executes Stages 1-7 and 10 of the defect-resolver pipeline (see
.claude/skills/defect-resolver/SKILL.md) headlessly, using only tools/ and
scripts/ -- no LLM reasoning. Stages 8 (apply changes) and 9 (validate) are
skipped, since authoring a real code fix requires a model in the loop; this
runner exists so the surrounding plumbing (ingest, guardrail, log
correlation, grounding, RCA construction, remediation-plan construction,
repo prep, PR request) can be regression-tested in CI without one.

Deterministic stand-ins for LLM-authored stages 5/6 (RCA and remediation)
are intentionally mechanical: they cite evidence the same way the skill is
required to, but don't reason about it -- callers comparing this output
against a real agent run should expect the agent's version to be better
reasoned, not structurally different.
"""
from __future__ import annotations

import argparse
import dataclasses
import json
import os
import re
import subprocess
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from tools.config import Settings, load
from tools.jira_client import get_issue
from tools.kb_retriever import load_patterns, retrieve
from tools.lockfile import DefectLock, LockHeldError
from tools.log_parser import extract_exceptions, parse, top_signatures
from tools.repo_mapper import load_registry, map_frames_to_repos
from tools.secrets import redact
from tools.sufficiency_check import score_ticket

PROJECT_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = PROJECT_ROOT / "scripts"
SKILL_REFS_DIR = PROJECT_ROOT / ".claude" / "skills" / "defect-resolver" / "references"


class OrchestratorError(RuntimeError):
    pass


def _audit(
    run_dir: Path,
    defect_id: str,
    event: str,
    detail: str,
    *,
    stage: int | None = None,
    duration_ms: int | None = None,
    decision: str | None = None,
    confidence: float | None = None,
) -> None:
    """Appends a structured, redacted JSON line to runs/<ID>/audit.log."""
    run_dir.mkdir(parents=True, exist_ok=True)
    entry: dict[str, Any] = {
        "timestamp": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "event": event,
        "detail": redact(detail),
    }
    if stage is not None:
        entry["stage"] = stage
    if duration_ms is not None:
        entry["duration_ms"] = duration_ms
    if decision is not None:
        entry["decision"] = decision
    if confidence is not None:
        entry["confidence"] = confidence
    with (run_dir / "audit.log").open("a") as f:
        f.write(json.dumps(entry) + "\n")


def _write_blocked(run_dir: Path, defect_id: str, reason: str, why: str, unblock: str) -> None:
    """Writes runs/<ID>/BLOCKED.md on a hard stop, explaining what stopped
    the run and exactly what a human needs to supply to unblock it."""
    ts = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    content = f"""# BLOCKED: {defect_id}

**Stopped at:** {reason}
**When:** {ts}

## Why

{why}

## What a human needs to supply

{unblock}
"""
    (run_dir / "BLOCKED.md").write_text(content)


def read_summary(run_dir: Path) -> str:
    """Renders runs/<ID>/audit.log's JSON lines as a human-readable timeline."""
    audit_path = run_dir / "audit.log"
    if not audit_path.exists():
        return f"no audit log found at {audit_path}"

    lines = []
    for raw_line in audit_path.read_text().splitlines():
        raw_line = raw_line.strip()
        if not raw_line:
            continue
        try:
            entry = json.loads(raw_line)
        except json.JSONDecodeError:
            lines.append(f"(unparseable audit line: {raw_line})")
            continue
        parts = [entry.get("timestamp", "?"), entry.get("event", "?")]
        if "stage" in entry:
            parts.append(f"stage={entry['stage']}")
        if "duration_ms" in entry:
            parts.append(f"({entry['duration_ms']}ms)")
        if "decision" in entry:
            parts.append(f"decision={entry['decision']}")
        if "confidence" in entry:
            parts.append(f"confidence={entry['confidence']}")
        header = " ".join(str(p) for p in parts)
        detail = entry.get("detail", "")
        lines.append(f"{header} -- {detail}" if detail else header)
    return "\n".join(lines)


def _write_json(run_dir: Path, name: str, data: Any) -> Path:
    path = run_dir / name
    path.write_text(json.dumps(data, indent=2, default=str) + "\n")
    return path


def _slugify(text: str, max_len: int = 40) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")
    return slug[:max_len] or "fix"


def _find_log_path(ticket: dict[str, Any], settings: Settings) -> Path | None:
    for attachment in ticket.get("attachments", []):
        path = attachment.get("path")
        if path:
            candidate = PROJECT_ROOT / path
            if candidate.exists():
                return candidate
    if settings.log_source_dir:
        candidate = Path(settings.log_source_dir)
        if candidate.exists():
            return candidate
    return None


def _build_rca(
    defect_id: str,
    ticket: dict[str, Any],
    clusters: list,
    kb_matches: list[dict[str, Any]],
) -> dict[str, Any]:
    top_cluster = clusters[0] if clusters else None
    kb_match = kb_matches[0] if kb_matches else None

    timeline = []
    if top_cluster:
        for occ in top_cluster.occurrences:
            timeline.append(
                {
                    "timestamp": occ["timestamp"],
                    "event": f"{top_cluster.exception_type} observed",
                    "evidence": f"log:{occ['line_number']}",
                }
            )

    root_cause = None
    hypotheses = []
    if top_cluster and kb_match:
        top_frame_desc = top_cluster.frames[0].raw if top_cluster.frames else "unknown frame"
        root_cause = (
            f"{top_cluster.exception_type} ({top_frame_desc}), "
            f"matching knowledge-base pattern '{kb_match['pattern_id']}' "
            f"({kb_match['why']})"
        )
    elif top_cluster:
        first_frame = top_cluster.frames[0].raw if top_cluster.frames else "unknown"
        hypotheses.append(
            {
                "statement": (
                    f"{top_cluster.exception_type} observed {top_cluster.count} time(s), "
                    f"first frame {first_frame}, but no knowledge-base pattern matched -- "
                    "cause not corroborated against a known pattern's preconditions."
                ),
                "confidence": 0.4,
                "falsified_by": (
                    "manual code read of the owning repo to confirm the failure mechanism"
                ),
            }
        )
    else:
        hypotheses.append(
            {
                "statement": "No exception cluster found in the analyzed log window.",
                "confidence": 0.1,
                "falsified_by": "a wider log time window or a different log source",
            }
        )

    confidence = 1.0
    if not kb_match:
        confidence = min(confidence, 0.6)
    if root_cause is None:
        confidence = min(confidence, 0.5)
    if not top_cluster:
        confidence = min(confidence, 0.1)

    return {
        "defect_id": defect_id,
        "timeline": timeline,
        "symptom": ticket.get("summary", ""),
        "root_cause": root_cause,
        "hypotheses": hypotheses,
        "blast_radius": (
            f"{top_cluster.count} occurrence(s) observed in the analyzed log window"
            if top_cluster
            else "unknown -- no exception cluster found"
        ),
        "kb_patterns_used": [kb_match["pattern_id"]] if kb_match else [],
        "confidence": round(confidence, 2),
    }


def _build_remediation(
    defect_id: str,
    clusters: list,
    kb_matches: list[dict[str, Any]],
    repo_mapping: dict[str, Any],
) -> dict[str, Any]:
    top_cluster = clusters[0] if clusters else None
    kb_match = kb_matches[0] if kb_matches else None
    top_repo = repo_mapping["repos"][0] if repo_mapping["repos"] else None

    if not (top_cluster and top_repo):
        return {"defect_id": defect_id, "items": []}

    top_frame = next(
        (f for f in top_cluster.frames if f.raw in top_repo["justifying_frames"]),
        top_cluster.frames[0],
    )
    cls_parts = (top_frame.cls or "Unknown").split(".")
    short_symbol = f"{cls_parts[-1]}.{top_frame.method}" if top_frame.method else cls_parts[-1]
    file_path = "src/main/java/" + "/".join(cls_parts) + ".java" if top_frame.cls else "unknown"

    evidence = [
        {"type": "log_line", "value": occ["line_number"]} for occ in top_cluster.occurrences[:5]
    ]
    if kb_match:
        evidence.append({"type": "kb_pattern_id", "value": kb_match["pattern_id"]})

    kb_pattern = None
    if kb_match:
        kb_pattern = next(
            (p for p in load_patterns() if p.id == kb_match["pattern_id"]), None
        )

    if kb_pattern and kb_pattern.canonical_fix:
        rationale = (
            f"{top_cluster.exception_type} matches knowledge-base pattern "
            f"'{kb_pattern.id}': {kb_pattern.canonical_fix}"
        )
        proposed_change = kb_pattern.canonical_fix
        test_to_add = kb_pattern.validation or "regression test covering the failing case"
        confidence = 0.75
        # A KB-grounded fix is typically a narrow, well-understood guard --
        # low risk of regressing already-working inputs. This tracks the
        # remediation's own blast radius, not the underlying defect's
        # severity (those are different axes).
        risk = "low"
    else:
        rationale = (
            f"{top_cluster.exception_type} observed {top_cluster.count} time(s) "
            f"at {top_frame.raw}; no knowledge-base pattern grounded this, so this "
            "item needs manual investigation before implementation."
        )
        proposed_change = "manual investigation required -- no grounded fix available"
        test_to_add = "regression test covering the failing case, once root cause is confirmed"
        confidence = 0.35
        risk = "medium"

    item = {
        "item_id": "item-1",
        "title": f"Fix {top_cluster.exception_type} in {short_symbol}",
        "repo": top_repo["repo"],
        "file_path": file_path,
        "symbol": short_symbol,
        "change_type": "fix",
        "rationale": rationale,
        "evidence": evidence,
        "proposed_change": proposed_change,
        "test_to_add": test_to_add,
        "confidence": confidence,
        "risk": risk,
        "depends_on": [],
    }
    return {"defect_id": defect_id, "items": [item]}


def _run_script(name: str, args: list[str], env: dict[str, str]) -> subprocess.CompletedProcess:
    result = subprocess.run(
        ["bash", str(SCRIPTS_DIR / name), *args],
        cwd=PROJECT_ROOT,
        env=env,
        capture_output=True,
        text=True,
    )
    if result.returncode != 0:
        raise OrchestratorError(
            redact(f"{name} {' '.join(args)} failed (exit {result.returncode}): {result.stderr}")
        )
    return result


def run_defect(
    defect_id: str, mode: str = "mock", defect_dry_run: bool = False
) -> dict[str, Any]:
    """defect_dry_run: performs every read (Jira, logs, KB) and every local
    git operation (clone, branch) for real under whatever `mode` implies,
    but always stubs the PR step -- create_pr.sh runs with GIT_PROVIDER=mock
    regardless of mode, so it prints the exact request it would send instead
    of POSTing to GitHub. Use this to preview a `live` run safely before
    actually promoting."""
    os.environ["RESOLVER_MODE"] = mode
    settings = load()
    run_dir = Path(settings.runs_dir) / defect_id
    run_dir.mkdir(parents=True, exist_ok=True)

    is_rerun = (run_dir / "audit.log").exists()

    try:
        lock = DefectLock(run_dir).acquire()
    except LockHeldError as e:
        raise OrchestratorError(str(e)) from None

    try:
        return _run_defect_locked(defect_id, mode, settings, run_dir, is_rerun, defect_dry_run)
    finally:
        lock.release()


def _run_defect_locked(
    defect_id: str,
    mode: str,
    settings: Settings,
    run_dir: Path,
    is_rerun: bool,
    defect_dry_run: bool = False,
) -> dict[str, Any]:
    script_env = {**os.environ}
    script_env.setdefault("WORKSPACE_DIR", settings.workspace_dir)
    script_env.setdefault("RUNS_DIR", settings.runs_dir)
    if defect_dry_run:
        # Always stub the PR step, no matter what mode/env says.
        script_env["GIT_PROVIDER"] = "mock"
    else:
        if mode != "live":
            default_git_provider = "mock"
        else:
            default_git_provider = os.environ.get("GIT_PROVIDER", "github")
        script_env.setdefault("GIT_PROVIDER", default_git_provider)

    if is_rerun:
        _audit(
            run_dir,
            defect_id,
            "rerun_detected",
            "prior run's audit.log exists; clone/branch/PR steps below are idempotent "
            "and will refresh/reuse existing state rather than duplicate it",
        )

    if defect_dry_run:
        _audit(
            run_dir,
            defect_id,
            "defect_dry_run",
            f"mode={mode} but --defect-dry-run set: PR step will be stubbed "
            "(GIT_PROVIDER forced to mock) regardless of mode",
        )

    # Stage 1 -- Ingest
    t0 = time.monotonic()
    ticket = get_issue(defect_id, settings=settings)
    _write_json(run_dir, "ticket.json", ticket)
    _audit(
        run_dir,
        defect_id,
        "ingest",
        f"resolved ticket via tools.jira_client (mode={mode})",
        stage=1,
        duration_ms=round((time.monotonic() - t0) * 1000),
    )

    # Stage 2 -- Guardrail gate
    t0 = time.monotonic()
    sufficiency = score_ticket(ticket, threshold=settings.sufficiency_threshold)
    _audit(
        run_dir,
        defect_id,
        "guardrail",
        f"sufficiency score={sufficiency['score']} verdict={sufficiency['verdict']}",
        stage=2,
        duration_ms=round((time.monotonic() - t0) * 1000),
        decision=sufficiency["verdict"],
    )
    if sufficiency["verdict"] != "sufficient":
        missing_list = "\n".join(
            f"- {m['question_to_ask']}" for m in sufficiency["missing"]
        )
        _write_blocked(
            run_dir,
            defect_id,
            reason="Stage 2 guardrail gate (insufficient ticket context)",
            why=(
                f"Sufficiency score {sufficiency['score']}/100, verdict "
                f"'{sufficiency['verdict']}'. The ticket doesn't have enough information "
                "to safely start root cause analysis without guessing."
            ),
            unblock=f"Answer these questions on the ticket, then re-run:\n\n{missing_list}",
        )
        _audit(
            run_dir,
            defect_id,
            "stopped",
            "insufficient ticket context; wrote BLOCKED.md, orchestrator halts "
            "(no interactive Q&A)",
        )
        return {"defect_id": defect_id, "stopped_at": "guardrail", "sufficiency": sufficiency}

    # Stage 3 -- Log correlation
    t0 = time.monotonic()
    log_path = _find_log_path(ticket, settings)
    events = parse(log_path) if log_path else []
    signatures = top_signatures(events, n=10)
    clusters = extract_exceptions(events)
    log_analysis = {
        "log_path": str(log_path.relative_to(PROJECT_ROOT)) if log_path else None,
        "top_signatures": signatures,
        "exception_clusters": [dataclasses.asdict(c) for c in clusters],
    }
    _write_json(run_dir, "log-analysis.json", log_analysis)
    _audit(
        run_dir,
        defect_id,
        "log_correlation",
        f"log={log_analysis['log_path']} clusters={len(clusters)}",
        stage=3,
        duration_ms=round((time.monotonic() - t0) * 1000),
    )

    # Stage 4 -- Grounding
    t0 = time.monotonic()
    log_excerpt = log_path.read_text() if log_path else ""
    kb_matches = retrieve(log_excerpt, ticket.get("summary", ""), top_k=3)
    _write_json(run_dir, "kb-matches.json", kb_matches)
    _audit(
        run_dir,
        defect_id,
        "grounding",
        f"matches={[m['pattern_id'] for m in kb_matches]}",
        stage=4,
        duration_ms=round((time.monotonic() - t0) * 1000),
        decision="grounded" if kb_matches else "ungrounded",
    )

    # Stage 5 -- RCA (deterministic stand-in)
    t0 = time.monotonic()
    rca = _build_rca(defect_id, ticket, clusters, kb_matches)
    _write_json(run_dir, "rca.json", rca)
    root_cause_state = "root_cause" if rca["root_cause"] else "hypothesis"
    _audit(
        run_dir,
        defect_id,
        "rca_complete",
        f"confidence={rca['confidence']} root_cause={'set' if rca['root_cause'] else 'null'}",
        stage=5,
        duration_ms=round((time.monotonic() - t0) * 1000),
        decision=root_cause_state,
        confidence=rca["confidence"],
    )

    # Stage 7 -- Repo preparation (mapping happens before Stage 6 so the
    # remediation plan can cite the resolved repo/file path)
    t0 = time.monotonic()
    registry = load_registry()
    top_frames = clusters[0].frames if clusters else []
    repo_mapping = map_frames_to_repos(
        top_frames, registry, max_repos=settings.max_repos_per_defect
    )
    _write_json(run_dir, "repo-mapping.json", repo_mapping)
    _audit(
        run_dir,
        defect_id,
        "repo_mapping",
        f"repos={[r['repo'] for r in repo_mapping['repos']]}",
        stage=7,
        duration_ms=round((time.monotonic() - t0) * 1000),
    )

    if not repo_mapping["repos"]:
        unmapped_classes = sorted({f.get("cls") for f in repo_mapping["unmapped"] if f.get("cls")})
        _write_blocked(
            run_dir,
            defect_id,
            reason="Stage 7 repo preparation (no repo mapping above confidence)",
            why=(
                "Every stack frame landed in the unmapped bucket -- none matched a "
                "prefix in config/repo-registry.yaml."
            ),
            unblock=(
                "Specify which repository owns the failing code, or add the correct "
                "prefix to config/repo-registry.yaml. Unmapped classes seen: "
                f"{unmapped_classes}"
            ),
        )
        _audit(run_dir, defect_id, "stopped", "no repo mapping above confidence; wrote BLOCKED.md")
        return {
            "defect_id": defect_id,
            "stopped_at": "repo_mapping",
            "sufficiency": sufficiency,
            "rca": rca,
            "repo_mapping": repo_mapping,
        }

    # Stage 6 -- Remediation plan (deterministic stand-in)
    t0 = time.monotonic()
    remediation = _build_remediation(defect_id, clusters, kb_matches, repo_mapping)
    _write_json(run_dir, "remediation.json", remediation)
    top_confidence = remediation["items"][0]["confidence"] if remediation["items"] else None
    _audit(
        run_dir,
        defect_id,
        "remediation_proposed",
        f"items={len(remediation['items'])}",
        stage=6,
        duration_ms=round((time.monotonic() - t0) * 1000),
        confidence=top_confidence,
    )

    top_repo = repo_mapping["repos"][0]
    _run_script(
        "clone_repo.sh",
        [
            "--repo", top_repo["repo"],
            "--url", top_repo["remote_url"],
            "--branch", top_repo["default_branch"],
            "--defect", defect_id,
        ],
        script_env,
    )
    slug = (
        _slugify(remediation["items"][0]["title"])
        if remediation["items"]
        else defect_id.lower()
    )
    branch_result = _run_script(
        "create_branch.sh",
        ["--repo", top_repo["repo"], "--defect", defect_id, "--slug", slug],
        script_env,
    )
    branch_name = branch_result.stdout.strip()

    # Stages 8/9 skipped -- no LLM in the loop to author or validate a fix.

    # Stage 10 -- Pull request (mock/dry-run only unless caller is in live mode)
    t0 = time.monotonic()
    body_file = run_dir / "pr-body.md"
    body_file.write_text(_render_pr_body(defect_id, ticket, rca, remediation))
    pr_title = (
        f"[{defect_id}] {remediation['items'][0]['title']}"
        if remediation["items"]
        else f"[{defect_id}]"
    )
    result = _run_script(
        "create_pr.sh",
        [
            "--repo", top_repo["repo"],
            "--defect", defect_id,
            "--head", branch_name,
            "--base", top_repo["default_branch"],
            "--title", pr_title,
            "--body-file", str(body_file),
        ],
        script_env,
    )
    pr_result = {"skipped": False, "url": result.stdout.strip()}
    pr_request_path = run_dir / "pr-request.json"
    if defect_dry_run and pr_request_path.exists():
        pr_result["stubbed_request"] = json.loads(pr_request_path.read_text())
    _audit(
        run_dir,
        defect_id,
        "pipeline_complete",
        f"pr={pr_result}",
        stage=10,
        duration_ms=round((time.monotonic() - t0) * 1000),
    )

    return {
        "defect_id": defect_id,
        "stopped_at": None,
        "sufficiency": sufficiency,
        "rca": rca,
        "remediation": remediation,
        "repo_mapping": repo_mapping,
        "branch": branch_name,
        "pr": pr_result,
    }


def _render_pr_body(
    defect_id: str, ticket: dict[str, Any], rca: dict[str, Any], remediation: dict[str, Any]
) -> str:
    items = remediation.get("items", [])
    what_changed = "\n".join(
        f"- **{i['file_path']} ({i['symbol']})**: {i['rationale']}" for i in items
    ) or "- (no remediation items -- orchestrator dry run)"

    def _format_evidence(e: dict[str, Any]) -> str:
        if e.get("type") == "log_line":
            return f"- log:{e.get('value')}"
        return f"- {e.get('type')}={e.get('value')}"

    evidence_lines = (
        "\n".join(_format_evidence(e) for i in items for e in i.get("evidence", []))
        or "- (none)"
    )

    return f"""## Defect

{defect_id} -- {ticket.get("summary", "")}

## Root cause

{rca.get("root_cause") or "(unconfirmed -- see hypotheses in rca.json)"}

## Evidence

{evidence_lines}

## What changed and why

{what_changed}

## Test coverage added

{items[0]["test_to_add"] if items else "(none -- orchestrator dry run, no code change authored)"}

## Risk and rollback

- **Risk**: {items[0]["risk"] if items else "unknown"}
- **Rollback**: revert this PR's merge commit.

## Validation performed

(none -- the deterministic orchestrator skips Stage 9 validation by design)

---

**AI-assisted -- requires human review.** This PR was generated by the
defect-resolver deterministic orchestrator from Jira ticket {defect_id}.
"""


def _cli() -> int:
    parser = argparse.ArgumentParser(description="Deterministic defect-resolver pipeline runner")
    parser.add_argument("--defect", required=True)
    parser.add_argument("--mode", default="mock", choices=["mock", "dry-run", "live"])
    parser.add_argument(
        "--summary",
        action="store_true",
        help="print a human-readable timeline from an existing run's audit.log instead of running",
    )
    parser.add_argument(
        "--defect-dry-run",
        action="store_true",
        help=(
            "perform every read and every local git operation for real under --mode, "
            "but always stub the PR step and print the exact request instead of "
            "sending it -- use to preview a live run safely"
        ),
    )
    args = parser.parse_args()

    if args.summary:
        os.environ.setdefault("RESOLVER_MODE", args.mode)
        settings = load()
        run_dir = Path(settings.runs_dir) / args.defect
        print(read_summary(run_dir))
        return 0

    result = run_defect(args.defect, mode=args.mode, defect_dry_run=args.defect_dry_run)
    print(json.dumps(result, indent=2, default=str))
    return 0 if result.get("stopped_at") is None else 1


if __name__ == "__main__":
    raise SystemExit(_cli())
