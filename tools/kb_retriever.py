"""Fix-pattern knowledge base: index builder and retriever.

Patterns live as markdown files with YAML frontmatter under
knowledge-base/patterns/. retrieve() scores patterns against a log excerpt and
ticket text and returns only patterns that clear a minimum score — no
fallback guessing when nothing matches.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

import yaml

PROJECT_ROOT = Path(__file__).resolve().parent.parent
PATTERNS_DIR = PROJECT_ROOT / "knowledge-base" / "patterns"
INDEX_PATH = PROJECT_ROOT / "knowledge-base" / "index.json"

FRONTMATTER_RE = re.compile(r"\A---\n(.*?)\n---\n(.*)\Z", re.DOTALL)

SIGNATURE_WEIGHT = 10
TOKEN_WEIGHT = 1
MIN_SCORE = 5

_STOPWORDS = {
    "the", "a", "an", "is", "are", "was", "were", "on", "in", "of", "to", "and",
    "or", "for", "with", "at", "by", "this", "that", "it", "be", "as", "from",
}


class PatternParseError(RuntimeError):
    pass


@dataclass(frozen=True)
class Pattern:
    id: str
    title: str
    category: str
    severity: str
    log_signatures: list[str] = field(default_factory=list)
    symptoms: list[str] = field(default_factory=list)
    root_causes: list[str] = field(default_factory=list)
    canonical_fix: str = ""
    anti_patterns: list[str] = field(default_factory=list)
    validation: str = ""
    tags: list[str] = field(default_factory=list)
    confidence_hint: float = 0.5
    source_file: str = ""


def _parse_pattern_file(path: Path) -> Pattern:
    text = path.read_text()
    match = FRONTMATTER_RE.match(text)
    if not match:
        raise PatternParseError(f"{path}: missing YAML frontmatter (--- ... ---)")
    frontmatter_raw, _body = match.groups()
    data = yaml.safe_load(frontmatter_raw) or {}
    if not isinstance(data, dict):
        raise PatternParseError(f"{path}: frontmatter must be a mapping")

    required = ("id", "title", "category", "severity")
    missing = [f for f in required if f not in data]
    if missing:
        raise PatternParseError(f"{path}: frontmatter missing required field(s): {missing}")

    return Pattern(
        id=data["id"],
        title=data["title"],
        category=data["category"],
        severity=data["severity"],
        log_signatures=list(data.get("log_signatures", [])),
        symptoms=list(data.get("symptoms", [])),
        root_causes=list(data.get("root_causes", [])),
        canonical_fix=str(data.get("canonical_fix", "")),
        anti_patterns=list(data.get("anti_patterns", [])),
        validation=str(data.get("validation", "")),
        tags=list(data.get("tags", [])),
        confidence_hint=float(data.get("confidence_hint", 0.5)),
        source_file=str(path.relative_to(PROJECT_ROOT)),
    )


def load_patterns(patterns_dir: Path = PATTERNS_DIR) -> list[Pattern]:
    if not patterns_dir.exists():
        raise PatternParseError(f"patterns directory not found: {patterns_dir}")
    patterns = [
        _parse_pattern_file(p) for p in sorted(patterns_dir.glob("*.md"))
    ]
    ids = [p.id for p in patterns]
    duplicates = {i for i in ids if ids.count(i) > 1}
    if duplicates:
        raise PatternParseError(f"duplicate pattern id(s): {duplicates}")
    return patterns


def build_index(
    patterns_dir: Path = PATTERNS_DIR, index_path: Path = INDEX_PATH
) -> list[dict[str, Any]]:
    patterns = load_patterns(patterns_dir)
    index = [asdict(p) for p in patterns]
    index_path.parent.mkdir(parents=True, exist_ok=True)
    index_path.write_text(json.dumps(index, indent=2) + "\n")
    return index


def _tokenize(text: str) -> set[str]:
    words = re.findall(r"[a-z0-9]+", text.lower())
    return {w for w in words if w not in _STOPWORDS and len(w) > 2}


def _load_index(index_path: Path = INDEX_PATH) -> list[dict[str, Any]]:
    if not index_path.exists():
        raise PatternParseError(
            f"index not found at {index_path}; run build_index() / --build-index first"
        )
    return json.loads(index_path.read_text())


def retrieve(
    log_excerpt: str,
    ticket_text: str,
    top_k: int = 3,
    index_path: Path = INDEX_PATH,
    min_score: int = MIN_SCORE,
) -> list[dict[str, Any]]:
    """Score indexed patterns against a log excerpt and ticket text.

    Returns [] when nothing clears min_score -- callers must not fall back to
    guessing a pattern when retrieval comes up empty.
    """
    patterns = _load_index(index_path)
    log_excerpt = log_excerpt or ""
    ticket_text = ticket_text or ""
    combined_text = f"{ticket_text}\n{log_excerpt}"
    query_tokens = _tokenize(combined_text)

    results: list[dict[str, Any]] = []
    for pattern in patterns:
        score = 0
        matched_signatures: list[str] = []
        for sig in pattern.get("log_signatures", []):
            try:
                if re.search(sig, log_excerpt):
                    matched_signatures.append(sig)
                    score += SIGNATURE_WEIGHT
            except re.error:
                continue

        pattern_tokens = _tokenize(
            " ".join(
                [pattern.get("title", "")]
                + pattern.get("symptoms", [])
                + pattern.get("tags", [])
            )
        )
        overlap = query_tokens & pattern_tokens
        score += len(overlap) * TOKEN_WEIGHT

        if score >= min_score:
            why_parts = []
            if matched_signatures:
                why_parts.append(f"matched log signature(s): {matched_signatures}")
            if overlap:
                why_parts.append(f"symptom/tag token overlap: {sorted(overlap)}")
            results.append(
                {
                    "pattern_id": pattern["id"],
                    "score": score,
                    "matched_signatures": matched_signatures,
                    "why": "; ".join(why_parts) if why_parts else "",
                }
            )

    results.sort(key=lambda r: r["score"], reverse=True)
    return results[:top_k]


def _cli() -> int:
    parser = argparse.ArgumentParser(description="Fix-pattern knowledge base")
    parser.add_argument("--build-index", action="store_true")
    parser.add_argument("--log", type=Path, help="path to a log file/excerpt")
    parser.add_argument("--text", type=str, default="", help="ticket summary/text")
    parser.add_argument("--top-k", type=int, default=3)
    args = parser.parse_args()

    if args.build_index:
        index = build_index()
        print(f"wrote {len(index)} pattern(s) to {INDEX_PATH}", file=sys.stderr)
        return 0

    log_excerpt = args.log.read_text() if args.log else ""
    results = retrieve(log_excerpt, args.text, top_k=args.top_k)
    print(json.dumps(results, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(_cli())
