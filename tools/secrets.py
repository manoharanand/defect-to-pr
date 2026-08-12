"""Secret access and redaction.

Every string written to the audit log, a PR body, or any other run artifact
must pass through redact() first.
"""
from __future__ import annotations

import os
import re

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
