"""Blast-radius guardrail: refuses changes to sensitive paths (migrations,
Terraform, build files, CI config, secrets) unless explicitly allowlisted
for the run. Enforced by scripts/commit_push.sh before every commit --
this check lives outside the agent's direct control, so it can't be
reasoned around.
"""
from __future__ import annotations

import argparse
import fnmatch
import json
from typing import Any

from tools.config import DEFAULT_BLAST_RADIUS_DENYLIST, load


def _matches(rel_path: str, pattern: str) -> bool:
    if fnmatch.fnmatch(rel_path, pattern):
        return True
    # "**/foo" should also match "foo" at the repo root, which plain
    # fnmatch won't do since the pattern requires a literal '/'.
    if pattern.startswith("**/") and fnmatch.fnmatch(rel_path, pattern[3:]):
        return True
    return False


def check(
    changed_files: list[str],
    denylist: list[str] | None = None,
    allowlist: list[str] | None = None,
) -> list[dict[str, Any]]:
    """Returns a violation dict per changed file that hits the denylist and
    isn't explicitly allowlisted. Empty list means the change is clear."""
    denylist = list(denylist) if denylist is not None else list(DEFAULT_BLAST_RADIUS_DENYLIST)
    allowlist = set(allowlist or [])

    violations = []
    for f in changed_files:
        if f in allowlist:
            continue
        for pattern in denylist:
            if _matches(f, pattern):
                violations.append({"file": f, "pattern": pattern})
                break
    return violations


def _cli() -> int:
    parser = argparse.ArgumentParser(description="Blast-radius denylist check")
    parser.add_argument("--files", nargs="*", default=[])
    parser.add_argument("--allow", nargs="*", default=[])
    args = parser.parse_args()

    try:
        denylist = list(load().blast_radius_denylist)
    except Exception:
        denylist = list(DEFAULT_BLAST_RADIUS_DENYLIST)

    violations = check(args.files, denylist=denylist, allowlist=args.allow)
    print(json.dumps(violations, indent=2))
    return 1 if violations else 0


if __name__ == "__main__":
    raise SystemExit(_cli())
