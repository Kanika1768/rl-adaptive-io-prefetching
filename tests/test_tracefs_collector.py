import json
import os
import threading
import time
from pathlib import Path

from collector.tracefs_collector import EVENTS, collect_events


TRACE_LINES = (
    "dd-123 [001] .... 123.456: block_bio_queue: "
    "8,0 R 100 + 8 [dd]\n"
    "dd-123 [001] .... 123.457: block_rq_issue: "
    "8,0 R 4096 () 100 + 8 none,0,0 [dd]\n"
    "dd-123 [001] .... 123.458: block_rq_complete: "
    "8,0 R () 100 + 8 [0]\n"
    "not a trace event\n"
)

NORMALIZED_FIELDS = {
    "schema_version",
    "timestamp",
    "timestamp_ns",
    "event",
    "pid",
    "process",
    "device",
    "device_major",
    "device_minor",
    "sector",
    "block_address",
    "nr_sectors",
    "size_bytes",
    "rwbs",
    "operation",
    "sequence",
    "workload_id",
    "workload_file",
    "workload_pid",
    "source",
    "request_id",
    "latency_us",
    "file_id",
    "file_offset",
}


def test_sample_trace_is_replayable_jsonl():
    sample_path = Path(__file__).parent / "fixtures" / "normalized_trace.jsonl"
    source_lines = sample_path.read_text(encoding="utf-8").splitlines()
    records = [json.loads(line) for line in source_lines]

    assert [record["sequence"] for record in records] == list(range(len(records)))
    assert {record["event"] for record in records} == set(EVENTS)
    for record in records:
        assert NORMALIZED_FIELDS <= record.keys()
        assert record["schema_version"] == 1
        assert record["source"] == "linux_tracepoint"
        assert record["request_id"] is None
        assert record["file_id"] is None
        assert record["file_offset"] is None
        assert record["latency_us"] is None

    replayed_lines = [json.dumps(json.loads(line)) for line in source_lines]
    assert [json.loads(line) for line in replayed_lines] == records


def make_tracefs(root, trace_pipe_content=""):
    tracefs = root / "tracing"
    tracefs.mkdir()
    trace_pipe = tracefs / "trace_pipe"
    if trace_pipe_content is None:
        os.mkfifo(trace_pipe)
    else:
        trace_pipe.write_text(trace_pipe_content, encoding="utf-8")
    for event_name in EVENTS:
        event_path = tracefs / "events" / "block" / event_name
        event_path.mkdir(parents=True)
        (event_path / "enable").write_text("0", encoding="utf-8")
    return tracefs


def test_collects_normalized_replayable_events_and_restores_state(
    tmp_path, monkeypatch
):
    tracefs = make_tracefs(tmp_path, TRACE_LINES)
    previously_enabled = (
        tracefs / "events" / "block" / "block_rq_issue" / "enable"
    )
    previously_enabled.write_text("1", encoding="utf-8")
    output = tmp_path / "traces" / "capture.jsonl"
    monkeypatch.setattr(os, "geteuid", lambda: 0)

    status = collect_events(
        1,
        output,
        tracefs=tracefs,
        workload_id="sequential-read",
        workload_file="/tmp/io_test.bin",
        workload_pid=456,
    )

    records = [json.loads(line) for line in output.read_text().splitlines()]
    assert status == 0
    assert len(records) == 3
    assert [record["event"] for record in records] == [
        "block_bio_queue",
        "block_rq_issue",
        "block_rq_complete",
    ]
    assert [record["sequence"] for record in records] == [0, 1, 2]
    assert len({record["sequence"] for record in records}) == 3
    assert all(record["workload_id"] == "sequential-read" for record in records)
    assert all(record["workload_file"] == "/tmp/io_test.bin" for record in records)
    assert all(record["workload_pid"] == 456 for record in records)
    assert all(NORMALIZED_FIELDS <= record.keys() for record in records)
    assert all(record["operation"] == "READ" for record in records)
    assert previously_enabled.read_text() == "1"
    assert all(
        (tracefs / "events" / "block" / event_name / "enable")
        .read_text()
        .strip()
        == ("1" if event_name == "block_rq_issue" else "0")
        for event_name in EVENTS
    )
    metadata = json.loads(
        output.with_suffix(output.suffix + ".metadata.json").read_text()
    )
    assert metadata["event_count"] == 3
    assert metadata["skipped_line_count"] == 1
    assert metadata["status"] == 0
    assert metadata["collection_started_at_ns"] <= metadata["collection_ended_at_ns"]


def test_stop_event_shuts_down_collection_and_restores_events(tmp_path, monkeypatch):
    tracefs = make_tracefs(tmp_path)
    monkeypatch.setattr(os, "geteuid", lambda: 0)
    stop_event = threading.Event()
    result = []
    output = tmp_path / "stopped.jsonl"
    read_fd, write_fd = os.pipe()
    original_open = os.open

    def open_trace_pipe(path, flags):
        if Path(path) == tracefs / "trace_pipe":
            return read_fd
        return original_open(path, flags)

    monkeypatch.setattr(os, "open", open_trace_pipe)

    collector = threading.Thread(
        target=lambda: result.append(
            collect_events(10, output, tracefs=tracefs, stop_event=stop_event)
        )
    )
    collector.start()
    deadline = time.monotonic() + 2
    issue_enable_path = (
        tracefs / "events" / "block" / "block_rq_issue" / "enable"
    )
    while time.monotonic() < deadline:
        issue_enabled = issue_enable_path.read_text()
        if issue_enabled == "1":
            break
        time.sleep(0.01)

    stop_event.set()
    collector.join(timeout=2)
    os.close(write_fd)

    assert not collector.is_alive()
    assert result == [0]
    assert all(
        (tracefs / "events" / "block" / event_name / "enable")
        .read_text()
        .strip()
        == "0"
        for event_name in EVENTS
    )


def test_missing_tracepoint_returns_error_and_restores_enabled_state(
    tmp_path, monkeypatch, capsys
):
    tracefs = make_tracefs(tmp_path)
    previously_enabled = (
        tracefs / "events" / "block" / "block_bio_queue" / "enable"
    )
    previously_enabled.write_text("1", encoding="utf-8")
    missing_event = tracefs / "events" / "block" / "block_rq_issue"
    (missing_event / "enable").unlink()
    missing_event.rmdir()
    monkeypatch.setattr(os, "geteuid", lambda: 0)
    output = tmp_path / "missing-event.jsonl"

    status = collect_events(1, output, tracefs=tracefs)

    assert status == 1
    assert "Missing trace event: block_rq_issue" in capsys.readouterr().err
    assert previously_enabled.read_text().strip() == "1"
    metadata = json.loads(
        output.with_suffix(output.suffix + ".metadata.json").read_text()
    )
    assert metadata["status"] == 1
