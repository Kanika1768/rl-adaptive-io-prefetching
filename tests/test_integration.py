import pytest

from collector.event_parser import parse_trace_line
from processor.metrics import calculate_metrics


def test_trace_parser_to_metrics_pipeline():
    trace_lines = [
        (
            "reader-10 [000] .... 1.000: block_rq_issue: "
            "8,0 R 4096 () 100 + 8 none,0,0 [reader]"
        ),
        (
            "reader-10 [000] .... 1.002: block_rq_complete: "
            "8,0 R () 100 + 8 none,0,0 [0]"
        ),
        (
            "writer-11 [000] .... 1.010: block_rq_issue: "
            "8,0 W 4096 () 200 + 8 none,0,0 [writer]"
        ),
        (
            "writer-11 [000] .... 1.013: block_rq_complete: "
            "8,0 W () 200 + 8 none,0,0 [0]"
        ),
    ]

    events = [parse_trace_line(line) for line in trace_lines]

    assert all(event is not None for event in events)

    metrics = calculate_metrics(events, 0.013)

    assert metrics["total_issue_events"] == 2
    assert metrics["total_requests"] == 2
    assert metrics["read_requests"] == 1
    assert metrics["write_requests"] == 1
    assert metrics["total_bytes"] == 8192
    assert metrics["completed_latency_samples"] == 2
    assert metrics["average_latency_ms"] == pytest.approx(2.5)


def test_malformed_trace_lines_are_excluded_from_metrics():
    trace_lines = [
        "not a trace event",
        (
            "reader-10 [000] .... 1.000: block_rq_issue: "
            "8,0 R 4096 () 100 + 8 none,0,0 [reader]"
        ),
    ]

    events = [
        event
        for line in trace_lines
        if (event := parse_trace_line(line)) is not None
    ]

    metrics = calculate_metrics(events, 1)

    assert len(events) == 1
    assert metrics["total_requests"] == 1
    assert metrics["completed_latency_samples"] == 0
