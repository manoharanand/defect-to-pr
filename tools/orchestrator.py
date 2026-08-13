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
from pathlib import Path
from typing import Any

from tools.config import Settings, load
from tools.jira_client import get_issue
from tools.kb_retriever import load_patterns, retrieve
from tools.log_parser import extract_exceptions, parse, top_signatures
from tools.repo_mapper import load_registry, map_frames_to_repos
from tools.secrets import redact
from tools.sufficiency_check import score_ticket

PROJECT_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = PROJECT_ROOT / "scripts"
SKILL_REFS_DIR = PROJECT_ROOT / ".claude" / "skills" / "defect-resolver" / "references"



class OrchestratorError(RuntimeError):
    pass


def _audit(run_dir: Path, defect_id: str, event: str, detail: str) -> None:
    run_dir.mkdir(parents=True, exist_ok=True)
    from datetime import datetime, timezone

    ts = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    line = f"{ts}\t{event}\t{redact(detail)}\n"
    with (run_dir / "audit.log").open("a") as f:
        f.write(line)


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


def run_defect(defect_id: str, mode: str = "mock") -> dict[str, Any]:
    os.environ["RESOLVER_MODE"] = mode
    settings = load()
    run_dir = Path(settings.runs_dir) / defect_id
    run_dir.mkdir(parents=True, exist_ok=True)

    default_git_provider = "mock" if mode != "live" else os.environ.get("GIT_PROVIDER", "github")
    script_env = {**os.environ}
    script_env.setdefault("WORKSPACE_DIR", settings.workspace_dir)
    script_env.setdefault("RUNS_DIR", settings.runs_dir)
    script_env.setdefault("GIT_PROVIDER", default_git_provider)

    # Stage 1 -- Ingest
    ticket = get_issue(defect_id, settings=settings)
    _write_json(run_dir, "ticket.json", ticket)
    _audit(run_dir, defect_id, "ingest", f"resolved ticket via tools.jira_client (mode={mode})")

    # Stage 2 -- Guardrail gate
    sufficiency = score_ticket(ticket, threshold=settings.sufficiency_threshold)
    _audit(
        run_dir,
        defect_id,
        "guardrail",
        f"sufficiency score={sufficiency['score']} verdict={sufficiency['verdict']}",
    )
    if sufficiency["verdict"] != "sufficient":
        _audit(
            run_dir,
            defect_id,
            "stopped",
            "insufficient ticket context; orchestrator halts (no interactive Q&A)",
        )
        return {"defect_id": defect_id, "stopped_at": "guardrail", "sufficiency": sufficiency}

    # Stage 3 -- Log correlation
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
    )

    # Stage 4 -- Grounding
    log_excerpt = log_path.read_text() if log_path else ""
    kb_matches = retrieve(log_excerpt, ticket.get("summary", ""), top_k=3)
    _write_json(run_dir, "kb-matches.json", kb_matches)
    _audit(run_dir, defect_id, "grounding", f"matches={[m['pattern_id'] for m in kb_matches]}")

    # Stage 5 -- RCA (deterministic stand-in)
    rca = _build_rca(defect_id, ticket, clusters, kb_matches)
    _write_json(run_dir, "rca.json", rca)
    root_cause_state = "set" if rca["root_cause"] else "null"
    _audit(
        run_dir,
        defect_id,
        "rca_complete",
        f"confidence={rca['confidence']} root_cause={root_cause_state}",
    )

    # Stage 7 -- Repo preparation (mapping happens before Stage 6 so the
    # remediation plan can cite the resolved repo/file path)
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
    )

    # Stage 6 -- Remediation plan (deterministic stand-in)
    remediation = _build_remediation(defect_id, clusters, kb_matches, repo_mapping)
    _write_json(run_dir, "remediation.json", remediation)
    _audit(run_dir, defect_id, "remediation_proposed", f"items={len(remediation['items'])}")

    branch_name = None
    if repo_mapping["repos"]:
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
    pr_result = {"skipped": True, "reason": "no repo mapped"}
    if repo_mapping["repos"] and branch_name:
        top_repo = repo_mapping["repos"][0]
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

    _audit(run_dir, defect_id, "pipeline_complete", f"pr={pr_result}")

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
    args = parser.parse_args()

    result = run_defect(args.defect, mode=args.mode)
    print(json.dumps(result, indent=2, default=str))
    return 0 if result.get("stopped_at") is None else 1


if __name__ == "__main__":
    raise SystemExit(_cli())
