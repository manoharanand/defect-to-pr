"""Structured log parsing: events, exception clustering, and top signatures.

Handles multi-line Java stack traces (with Caused by: chains) and Python
tracebacks. A "header" line (timestamp + level + thread + logger + message)
starts a new event; any line that doesn't match the header pattern is treated
as a continuation of the previous event (stack trace text) -- this is how
multi-line traces get attached without needing blank-line delimiters.
"""
from __future__ import annotations

import argparse
import json
import re
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

HEADER_RE = re.compile(
    r"^(?P<timestamp>\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?Z?)\s+"
    r"(?P<level>[A-Z]+)\s+"
    r"\[(?P<thread>[^\]]+)\]\s+"
    r"(?P<logger>\S+)\s+"
    r"(?:\[traceId=(?P<trace_id>[^\]]+)\]\s+)?"
    r"-\s+(?P<message>.*)$"
)

JAVA_FRAME_RE = re.compile(
    r"^\s*at\s+(?P<class>[\w.$/]+)\.(?P<method>[\w<>]+)\("
    r"(?:(?P<file>[^:()]+):(?P<line>\d+)|(?P<native>Native Method)|(?P<unknown>[^)]*))\)\s*$"
)
JAVA_CAUSED_BY_RE = re.compile(r"^\s*Caused by:\s*(?P<exception>[\w.$]+):?\s*(?P<message>.*)$")
JAVA_EXCEPTION_HEADER_RE = re.compile(
    r"^(?P<exception>[\w.$]+(?:Exception|Error)):\s*(?P<message>.*)$"
)

PY_FRAME_RE = re.compile(
    r'^\s*File "(?P<file>[^"]+)", line (?P<line>\d+), in (?P<function>.+)$'
)
PY_TRACEBACK_START_RE = re.compile(r"^Traceback \(most recent call last\):\s*$")
PY_EXCEPTION_TAIL_RE = re.compile(r"^(?P<exception>[\w.]+):\s*(?P<message>.*)$")

SEVERITY_WEIGHT = {"ERROR": 100, "FATAL": 100, "WARN": 10, "WARNING": 10, "INFO": 1, "DEBUG": 1}


@dataclass
class Frame:
    raw: str
    kind: str  # "java" | "python" | "other"
    cls: str | None = None
    method: str | None = None
    file: str | None = None
    line: int | None = None


@dataclass
class LogEvent:
    line_number: int
    timestamp: str | None
    level: str | None
    logger: str | None
    thread: str | None
    trace_id: str | None
    message: str
    stack_lines: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _parse_timestamp(ts: str) -> datetime | None:
    if not ts:
        return None
    normalized = ts[:-1] + "+00:00" if ts.endswith("Z") else ts
    try:
        return datetime.fromisoformat(normalized)
    except ValueError:
        return None


def parse(
    path: str | Path,
    since: str | None = None,
    until: str | None = None,
    correlation_id: str | None = None,
) -> list[LogEvent]:
    """Parse a log file into structured events.

    since/until are ISO-8601 timestamp strings bounding the time window.
    correlation_id filters to events carrying that trace id (events without
    a trace id, e.g. continuation lines, are kept if their parent event
    matches).
    """
    path = Path(path)
    since_dt = _parse_timestamp(since) if since else None
    until_dt = _parse_timestamp(until) if until else None

    events: list[LogEvent] = []
    current: LogEvent | None = None

    with path.open() as f:
        for line_number, raw_line in enumerate(f, start=1):
            line = raw_line.rstrip("\n")
            match = HEADER_RE.match(line)
            if match:
                gd = match.groupdict()
                current = LogEvent(
                    line_number=line_number,
                    timestamp=gd["timestamp"],
                    level=gd["level"],
                    logger=gd["logger"],
                    thread=gd["thread"],
                    trace_id=gd["trace_id"],
                    message=gd["message"],
                )
                events.append(current)
            elif line.strip() and current is not None:
                current.stack_lines.append(line)
            # blank lines and lines before the first header are dropped

    if since_dt or until_dt:
        filtered = []
        for e in events:
            ts = _parse_timestamp(e.timestamp) if e.timestamp else None
            if ts is None:
                filtered.append(e)
                continue
            if since_dt and ts < since_dt:
                continue
            if until_dt and ts > until_dt:
                continue
            filtered.append(e)
        events = filtered

    if correlation_id:
        events = [e for e in events if e.trace_id == correlation_id]

    return events


def _parse_java_frame(line: str) -> Frame | None:
    m = JAVA_FRAME_RE.match(line)
    if not m:
        return None
    gd = m.groupdict()
    return Frame(
        raw=line.strip(),
        kind="java",
        cls=gd["class"],
        method=gd["method"],
        file=gd.get("file"),
        line=int(gd["line"]) if gd.get("line") else None,
    )


def _parse_python_frame(line: str) -> Frame | None:
    m = PY_FRAME_RE.match(line)
    if not m:
        return None
    gd = m.groupdict()
    return Frame(
        raw=line.strip(),
        kind="python",
        cls=None,
        method=gd["function"],
        file=gd["file"],
        line=int(gd["line"]),
    )


@dataclass
class ExceptionCluster:
    signature: str
    exception_type: str
    message: str
    frames: list[Frame]
    occurrences: list[dict[str, Any]]
    count: int
    first_occurrence: str | None
    last_occurrence: str | None

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        return d


def _extract_single_exception(event: LogEvent) -> tuple[str, str, list[Frame]] | None:
    """Extract (exception_type, message, frames) for the *primary* exception
    in an event's stack lines (the first Caused-by chain link is ignored for
    clustering purposes -- callers can inspect stack_lines for the full chain).
    """
    lines = event.stack_lines
    if not lines:
        return None

    # Java: first non-frame line that looks like "some.Exception: message"
    for line in lines:
        m = JAVA_EXCEPTION_HEADER_RE.match(line.strip())
        if m:
            frames = [f for raw in lines if (f := _parse_java_frame(raw))]
            if frames:
                return m.group("exception"), m.group("message"), frames

    # Python: Traceback ... followed by frames, tail line is "Exception: message"
    if any(PY_TRACEBACK_START_RE.match(raw) for raw in lines):
        frames = [f for raw in lines if (f := _parse_python_frame(raw))]
        tail = lines[-1].strip() if lines else ""
        m = PY_EXCEPTION_TAIL_RE.match(tail)
        if m and frames:
            return m.group("exception"), m.group("message"), frames

    return None


def extract_exceptions(events: list[LogEvent]) -> list[ExceptionCluster]:
    """Group events carrying an exception into clusters by (type, top frame)."""
    clusters: dict[str, dict[str, Any]] = {}

    for event in events:
        extracted = _extract_single_exception(event)
        if not extracted:
            continue
        exception_type, message, frames = extracted
        top_frame_key = frames[0].raw if frames else ""
        signature = f"{exception_type}|{top_frame_key}"

        occurrence = {
            "line_number": event.line_number,
            "timestamp": event.timestamp,
            "trace_id": event.trace_id,
        }

        if signature not in clusters:
            clusters[signature] = {
                "signature": signature,
                "exception_type": exception_type,
                "message": message,
                "frames": frames,
                "occurrences": [occurrence],
            }
        else:
            clusters[signature]["occurrences"].append(occurrence)

    result = []
    for c in clusters.values():
        occurrences = sorted(c["occurrences"], key=lambda o: o["line_number"])
        result.append(
            ExceptionCluster(
                signature=c["signature"],
                exception_type=c["exception_type"],
                message=c["message"],
                frames=c["frames"],
                occurrences=occurrences,
                count=len(occurrences),
                first_occurrence=occurrences[0]["timestamp"],
                last_occurrence=occurrences[-1]["timestamp"],
            )
        )
    result.sort(key=lambda c: c.count, reverse=True)
    return result


_ID_RE = re.compile(r"\d+")


def _normalize_message(message: str) -> str:
    return _ID_RE.sub("#", message)


def top_signatures(events: list[LogEvent], n: int = 5) -> list[dict[str, Any]]:
    """Deduplicated error signatures ranked by frequency x severity.

    Each result carries the log line numbers that produced it as evidence.
    """
    groups: dict[tuple[str, str, str], dict[str, Any]] = {}

    for event in events:
        level = (event.level or "INFO").upper()
        template = _normalize_message(event.message)
        key = (level, event.logger or "", template)
        if key not in groups:
            groups[key] = {
                "level": level,
                "logger": event.logger,
                "message_template": template,
                "example_message": event.message,
                "evidence_line_numbers": [],
            }
        groups[key]["evidence_line_numbers"].append(event.line_number)

    scored = []
    for g in groups.values():
        count = len(g["evidence_line_numbers"])
        weight = SEVERITY_WEIGHT.get(g["level"], 1)
        scored.append(
            {
                "signature": f"{g['level']}|{g['logger']}|{g['message_template']}",
                "level": g["level"],
                "logger": g["logger"],
                "message_template": g["message_template"],
                "example_message": g["example_message"],
                "count": count,
                "score": count * weight,
                "evidence_line_numbers": g["evidence_line_numbers"][:10],
            }
        )

    scored.sort(key=lambda s: s["score"], reverse=True)
    return scored[:n]


def _cli() -> int:
    parser = argparse.ArgumentParser(description="Structured log parser")
    parser.add_argument("--file", type=Path, required=True)
    parser.add_argument("--since", type=str, default=None)
    parser.add_argument("--until", type=str, default=None)
    parser.add_argument("--correlation-id", type=str, default=None)
    parser.add_argument("--top", type=int, default=5)
    args = parser.parse_args()

    events = parse(
        args.file, since=args.since, until=args.until, correlation_id=args.correlation_id
    )
    signatures = top_signatures(events, n=args.top)
    print(json.dumps(signatures, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(_cli())
