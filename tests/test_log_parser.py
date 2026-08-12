from pathlib import Path

from tools.log_parser import extract_exceptions, parse, top_signatures

PROJECT_ROOT = Path(__file__).resolve().parent.parent
FIXTURE_LOG = PROJECT_ROOT / "fixtures" / "logs" / "app-2026-08-10.log"


def _write(tmp_path: Path, name: str, content: str) -> Path:
    p = tmp_path / name
    p.write_text(content)
    return p


def test_parse_fixture_log_produces_events():
    events = parse(FIXTURE_LOG)
    assert len(events) > 100
    assert all(e.level for e in events)


def test_parse_attaches_multiline_stack_trace_to_event():
    events = parse(FIXTURE_LOG)
    npe_events = [e for e in events if "applyDiscount failed" in e.message]
    assert len(npe_events) == 3
    for e in npe_events:
        assert any("NullPointerException" in line for line in e.stack_lines)
        assert any("CheckoutService.applyDiscount" in line for line in e.stack_lines)


def test_extract_exceptions_clusters_repeated_npe():
    events = parse(FIXTURE_LOG)
    clusters = extract_exceptions(events)
    assert len(clusters) >= 1
    top = clusters[0]
    assert top.exception_type == "java.lang.NullPointerException"
    assert top.count == 3
    assert len(top.occurrences) == 3
    assert top.first_occurrence <= top.last_occurrence
    # full multi-frame stack captured, including the deepest frame
    frame_texts = [f.raw for f in top.frames]
    assert any("CheckoutService.applyDiscount" in f for f in frame_texts)
    assert any("CheckoutController.checkout" in f for f in frame_texts)
    assert len(frame_texts) >= 8


def test_extract_exceptions_handles_unmappable_third_party_frame():
    events = parse(FIXTURE_LOG)
    clusters = extract_exceptions(events)
    frame_classes = [f.cls for f in clusters[0].frames]
    assert any(c and c.startswith("org.springframework") for c in frame_classes)
    assert any(c and c.startswith("java.base/java.lang") for c in frame_classes)


def test_top_signatures_ranks_error_above_frequent_info(tmp_path):
    log = _write(
        tmp_path,
        "app.log",
        "\n".join(
            [
                f"2026-08-10T09:00:0{i}.000Z INFO  [t-1] com.acme.Foo - routine ping {i}"
                for i in range(5)
            ]
            + [
                "2026-08-10T09:00:10.000Z ERROR [t-1] com.acme.Foo - something broke id=99",
            ]
        ),
    )
    events = parse(log)
    sigs = top_signatures(events, n=5)
    assert sigs[0]["level"] == "ERROR"
    assert sigs[0]["count"] == 1
    assert sigs[0]["evidence_line_numbers"] == [6]


def test_parse_respects_correlation_id_filter():
    events = parse(FIXTURE_LOG, correlation_id="does-not-exist")
    assert events == []


def test_parse_handles_python_traceback(tmp_path):
    log = _write(
        tmp_path,
        "py.log",
        "2026-08-10T09:00:00.000Z ERROR [main] app.worker - job failed\n"
        "Traceback (most recent call last):\n"
        '  File "app/worker.py", line 42, in process\n'
        "    result = handler(payload)\n"
        '  File "app/handler.py", line 10, in handler\n'
        "    return payload['missing']\n"
        "KeyError: 'missing'\n",
    )
    events = parse(log)
    clusters = extract_exceptions(events)
    assert len(clusters) == 1
    assert clusters[0].exception_type == "KeyError"
    assert len(clusters[0].frames) == 2
    assert clusters[0].frames[0].file == "app/worker.py"


def test_extract_exceptions_ignores_events_without_stack_trace(tmp_path):
    log = _write(
        tmp_path,
        "app.log",
        "2026-08-10T09:00:00.000Z INFO  [t-1] com.acme.Foo - all good\n",
    )
    events = parse(log)
    assert extract_exceptions(events) == []
