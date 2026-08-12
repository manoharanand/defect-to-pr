"""Maps stack trace frames to the git repository that owns them.

Uses longest-prefix matching against config/repo-registry.yaml. Frames that
match no registered prefix (third-party libraries, framework internals) are
surfaced in an `unmapped` bucket rather than silently dropped -- the caller
decides what to do with them.
"""
from __future__ import annotations

import argparse
import json
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

import yaml

from tools.log_parser import Frame, extract_exceptions, parse

PROJECT_ROOT = Path(__file__).resolve().parent.parent
REGISTRY_PATH = PROJECT_ROOT / "config" / "repo-registry.yaml"

DEFAULT_MAX_REPOS = 3


class RegistryError(RuntimeError):
    pass


@dataclass(frozen=True)
class RegistryEntry:
    prefix: str
    repo: str
    remote_url: str
    default_branch: str
    language: str
    owners: list[str] = field(default_factory=list)


def load_registry(registry_path: Path = REGISTRY_PATH) -> list[RegistryEntry]:
    if not registry_path.exists():
        raise RegistryError(f"repo registry not found: {registry_path}")
    with registry_path.open() as f:
        data = yaml.safe_load(f) or {}
    entries = data.get("repos", [])
    if not entries:
        raise RegistryError(f"repo registry has no 'repos' entries: {registry_path}")
    return [
        RegistryEntry(
            prefix=e["prefix"],
            repo=e["repo"],
            remote_url=e["remote_url"],
            default_branch=e.get("default_branch", "main"),
            language=e.get("language", "unknown"),
            owners=list(e.get("owners", [])),
        )
        for e in entries
    ]


def _best_prefix_match(cls: str, registry: list[RegistryEntry]) -> RegistryEntry | None:
    """Longest-prefix match: cls must equal the prefix or start with prefix + '.'."""
    best: RegistryEntry | None = None
    for entry in registry:
        if cls == entry.prefix or cls.startswith(entry.prefix + "."):
            if best is None or len(entry.prefix) > len(best.prefix):
                best = entry
    return best


def map_frames_to_repos(
    frames: list[Frame],
    registry: list[RegistryEntry],
    max_repos: int = DEFAULT_MAX_REPOS,
) -> dict[str, Any]:
    """Rank repos by which stack frames justify them, weighting frames near
    the top of the stack (index 0 = where the failure originated) more
    heavily than deeper frames.

    Returns {"repos": [{repo, remote_url, default_branch, language, owners,
    confidence, justifying_frames}], "unmapped": [frame, ...]}.
    """
    per_repo_weight: dict[str, float] = {}
    per_repo_frames: dict[str, list[Frame]] = {}
    per_repo_entry: dict[str, RegistryEntry] = {}
    unmapped: list[Frame] = []

    for index, frame in enumerate(frames):
        weight = 1.0 / (1 + index)
        cls = frame.cls
        entry = _best_prefix_match(cls, registry) if cls else None
        if entry is None:
            unmapped.append(frame)
            continue
        per_repo_weight[entry.repo] = per_repo_weight.get(entry.repo, 0.0) + weight
        per_repo_frames.setdefault(entry.repo, []).append(frame)
        per_repo_entry[entry.repo] = entry

    total_weight = sum(per_repo_weight.values())
    ranked = sorted(per_repo_weight.items(), key=lambda kv: kv[1], reverse=True)

    repos = []
    for repo_name, weight in ranked[:max_repos]:
        entry = per_repo_entry[repo_name]
        confidence = round(weight / total_weight, 3) if total_weight else 0.0
        repos.append(
            {
                "repo": entry.repo,
                "remote_url": entry.remote_url,
                "default_branch": entry.default_branch,
                "language": entry.language,
                "owners": entry.owners,
                "confidence": confidence,
                "justifying_frames": [f.raw for f in per_repo_frames[repo_name]],
            }
        )

    return {
        "repos": repos,
        "unmapped": [asdict(f) for f in unmapped],
    }


def _cli() -> int:
    parser = argparse.ArgumentParser(description="Map stack trace frames to owning repos")
    parser.add_argument("--from-log", type=Path, required=True)
    parser.add_argument("--max-repos", type=int, default=DEFAULT_MAX_REPOS)
    parser.add_argument("--registry", type=Path, default=REGISTRY_PATH)
    args = parser.parse_args()

    events = parse(args.from_log)
    clusters = extract_exceptions(events)
    if not clusters:
        empty = {"repos": [], "unmapped": [], "note": "no exceptions found in log"}
        print(json.dumps(empty, indent=2))
        return 0

    # Use the most frequent exception cluster's frames as the mapping input.
    frames = clusters[0].frames
    registry = load_registry(args.registry)
    result = map_frames_to_repos(frames, registry, max_repos=args.max_repos)
    print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(_cli())
