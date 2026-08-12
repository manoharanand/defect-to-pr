"""Read-only Jira ticket access, normalized to a stable shape.

Backend is chosen by RESOLVER_MODE: mock reads fixtures/jira/<ID>.json,
dry-run and live call the real Jira REST v3 API with token auth. Both
backends return the same normalized dict shape via normalize_issue(), so
callers never need to know which backend served the ticket.

Intentionally read-only: no transition or comment-write methods here.
"""
from __future__ import annotations

import argparse
import base64
import json
import re
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

from tools.config import Settings, load
from tools.secrets import redact

PROJECT_ROOT = Path(__file__).resolve().parent.parent
FIXTURES_DIR = PROJECT_ROOT / "fixtures" / "jira"


class JiraClientError(RuntimeError):
    pass


def _adf_to_text(node: Any) -> str:
    """Flatten a (subset of) Atlassian Document Format into plain text."""
    if node is None:
        return ""
    if isinstance(node, str):
        return node
    if not isinstance(node, dict):
        return ""

    if node.get("type") == "text":
        return str(node.get("text", ""))

    parts = [_adf_to_text(child) for child in node.get("content", [])]
    joined = "\n".join(p for p in parts if p)
    return joined


def _as_text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    return _adf_to_text(value)


def normalize_issue(raw: dict[str, Any]) -> dict[str, Any]:
    fields = raw.get("fields", {}) or {}

    versions = fields.get("versions") or []
    affected_version = versions[0].get("name", "") if versions else ""

    comments_raw = (fields.get("comment") or {}).get("comments", [])
    comments = [
        {
            "author": (c.get("author") or {}).get("displayName"),
            "created": c.get("created"),
            "body": _as_text(c.get("body")),
        }
        for c in comments_raw
    ]

    attachments = [
        {
            "filename": a.get("filename"),
            "path": a.get("path"),
            "mimeType": a.get("mimeType"),
            "created": a.get("created"),
        }
        for a in (fields.get("attachment") or [])
    ]

    reporter_raw = fields.get("reporter")
    reporter = (
        {
            "displayName": reporter_raw.get("displayName"),
            "emailAddress": reporter_raw.get("emailAddress"),
        }
        if reporter_raw
        else None
    )

    return {
        "id": raw.get("key"),
        "summary": fields.get("summary", "") or "",
        "description": _as_text(fields.get("description")),
        "priority": (fields.get("priority") or {}).get("name"),
        "components": [c.get("name") for c in (fields.get("components") or []) if c.get("name")],
        "labels": list(fields.get("labels") or []),
        "environment": fields.get("environment") or "",
        "affected_version": affected_version,
        "comments": comments,
        "attachments": attachments,
        "created": fields.get("created"),
        "reporter": reporter,
    }


def _load_fixture(defect_id: str) -> dict[str, Any]:
    path = FIXTURES_DIR / f"{defect_id}.json"
    if not path.exists():
        raise JiraClientError(f"no fixture found for {defect_id!r} at {path}")
    with path.open() as f:
        return json.load(f)


def _fetch_from_api(defect_id: str, settings: Settings) -> dict[str, Any]:
    if not (settings.jira_base_url and settings.jira_email and settings.jira_api_token):
        raise JiraClientError(
            f"mode={settings.mode!r} requires JIRA_BASE_URL, JIRA_EMAIL, and "
            f"JIRA_API_TOKEN to fetch {defect_id!r} from the real Jira API"
        )

    url = f"{settings.jira_base_url.rstrip('/')}/rest/api/3/issue/{defect_id}"
    credentials = f"{settings.jira_email}:{settings.jira_api_token}"
    auth_header = base64.b64encode(credentials.encode()).decode()

    request = urllib.request.Request(url)
    request.add_header("Authorization", f"Basic {auth_header}")
    request.add_header("Accept", "application/json")

    try:
        with urllib.request.urlopen(request, timeout=15) as response:
            return json.loads(response.read())
    except urllib.error.HTTPError as e:
        raise JiraClientError(
            redact(f"Jira API request for {defect_id!r} failed: HTTP {e.code} {e.reason}")
        ) from None
    except urllib.error.URLError as e:
        raise JiraClientError(
            redact(f"Jira API request for {defect_id!r} failed: {e.reason}")
        ) from None


def get_issue(defect_id: str, settings: Settings | None = None) -> dict[str, Any]:
    settings = settings or load()
    if settings.mode == "mock":
        raw = _load_fixture(defect_id)
    else:
        raw = _fetch_from_api(defect_id, settings)
    return normalize_issue(raw)


def _cli() -> int:
    parser = argparse.ArgumentParser(description="Fetch and normalize a Jira issue")
    parser.add_argument("--id", required=True, help="defect id, e.g. DEF-1234")
    args = parser.parse_args()

    if not re.match(r"^[A-Z][A-Z0-9]*-\d+$", args.id):
        raise SystemExit(f"invalid defect id format: {args.id!r}")

    issue = get_issue(args.id)
    print(json.dumps(issue, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(_cli())
