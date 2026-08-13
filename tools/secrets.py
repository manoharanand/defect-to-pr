"""Secret access, redaction, and scanning.

Every string written to the audit log, a PR body, or any other run artifact
must pass through redact() first. find_matches()/scan_paths() back the
secret-scanning CLI used by scripts/scan_secrets.sh and the pre-commit hook.
"""
from __future__ import annotations

import argparse
import os
import re
import sys
from pathlib import Path

# Env var names that hold secret values. Their literal values are scrubbed
# from any text passed to redact(), regardless of shape.
SECRET_ENV_VARS = ("JIRA_API_TOKEN", "GITHUB_TOKEN")

_TOKEN_PATTERNS: list[re.Pattern[str]] = [
    re.compile(r"ghp_[A-Za-z0-9]{36,}"),
    re.compile(r"github_pat_[A-Za-z0-9_]{20,}"),
    re.compile(r"gho_[A-Za-z0-9]{36,}"),
    re.compile(r"ATATT3[A-Za-z0-9_=\-]{20,}"),  # Atlassian API token
    re.compile(r"eyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+"),  # JWT
    re.compile(r"(?i)\bBasic\s+[A-Za-z0-9+/=]{8,}"),
    re.compile(r"(?i)\bBearer\s+[A-Za-z0-9._~+/=\-]{8,}"),
]

_REDACTED = "[REDACTED]"


class SecretNotFoundError(RuntimeError):
    pass


def get_secret(name: str) -> str:
    """Read a secret from the environment at call time. Never cache the value."""
    value = os.environ.get(name)
    if not value:
        raise SecretNotFoundError(f"secret {name!r} is not set in the environment")
    return value


def redact(text: str) -> str:
    """Scrub token-shaped strings and any currently-loaded secret values from text."""
    if not text:
        return text

    redacted = text
    for name in SECRET_ENV_VARS:
        value = os.environ.get(name)
        if value:
            redacted = redacted.replace(value, f"[REDACTED:{name}]")

    for pattern in _TOKEN_PATTERNS:
        redacted = pattern.sub(_REDACTED, redacted)

    return redacted


def find_matches(text: str) -> list[str]:
    """Returns a description per token-shaped substring found in text."""
    findings = []
    for pattern in _TOKEN_PATTERNS:
        for m in pattern.finditer(text):
            findings.append(f"matched {pattern.pattern!r} at offset {m.start()}")
    return findings


def scan_paths(paths: list[Path]) -> dict[str, list[str]]:
    """Scans files (recursing into directories) for token-shaped strings.
    Returns {relative_or_given_path: [finding, ...]} for files with hits."""
    results: dict[str, list[str]] = {}
    for base in paths:
        files = [base] if base.is_file() else sorted(p for p in base.rglob("*") if p.is_file())
        for f in files:
            try:
                text = f.read_text(errors="ignore")
            except OSError:
                continue
            matches = find_matches(text)
            if matches:
                results[str(f)] = matches
    return results


def _cli() -> int:
    parser = argparse.ArgumentParser(description="Scan files/directories for secret-shaped strings")
    parser.add_argument("paths", nargs="+", type=Path)
    args = parser.parse_args()

    results = scan_paths(args.paths)
    if results:
        for path, findings in results.items():
            print(f"{path}: {len(findings)} secret-shaped match(es)", file=sys.stderr)
        print("FAIL: secret-shaped strings found", file=sys.stderr)
        return 1

    print("OK: no secret-shaped strings found", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(_cli())
