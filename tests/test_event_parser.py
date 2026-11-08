
from collector.event_parser import parse_trace_line


def test_parse_issue_event():
    line = (
        "worker-123 [001] .... 123.456: block_rq_issue: "
        "8,0 RA 4096 () 100 + 8 none,0,0 [worker]"
    )

    result = parse_trace_line(line)

    assert result is not None
    assert result["schema_version"] == 1
    assert result["timestamp"] == 123.456
    assert result["timestamp_ns"] == 123456000000
    assert result["event"] == "block_rq_issue"
    assert result["operation"] == "READ"
    assert result["pid"] == 123
    assert result["process"] == "worker"
    assert result["device"] == "8:0"
    assert result["device_major"] == 8
    assert result["device_minor"] == 0
    assert result["rwbs"] == "RA"
    assert result["sector"] == 100
    assert result["block_address"] == 100
    assert result["nr_sectors"] == 8
    assert result["bytes"] == 4096
    assert result["size_bytes"] == 4096
    assert result["latency_us"] is None
    assert result["file_id"] is None
    assert result["file_offset"] is None
    assert result["request_id"] is None
    assert result["source"] == "linux_tracepoint"
    assert result["sequence"] is None
    assert result["workload_id"] is None
    assert result["workload_file"] is None
    assert result["workload_pid"] is None


def test_parse_completion_event():
    line = (
        "worker-123 [001] .... 123.500: block_rq_complete: "
        "8,0 W () 100 + 8 be,0,4 [0]"
    )

    result = parse_trace_line(line)

    assert result is not None
    assert result["event"] == "block_rq_complete"
    assert result["operation"] == "WRITE"
    assert result["size_bytes"] == 4096
    assert result["sector"] == 100
    assert result["nr_sectors"] == 8
    assert result["error"] == 0


def test_parse_write_issue_event():
    line = (
        "python-11147 [000] .... 8389.752801: block_rq_issue: "
        "253,0 W 8192 () 15289568 + 16 be,0,4 [python]"
    )

    result = parse_trace_line(line)

    assert result is not None
    assert result["rwbs"] == "W"
    assert result["operation"] == "WRITE"
    assert result["bytes"] == 8192
    assert result["sector"] == 15289568
    assert result["nr_sectors"] == 16


def test_parse_unusual_flags():
    line = (
        "worker-123 [001] .... 123.456: block_rq_issue: "
        "11,0 N 8 () 0 + 0 none,0,0 [worker]"
    )

    result = parse_trace_line(line)

    assert result is not None
    assert result["rwbs"] == "N"
    assert result["sector"] == 0
    assert result["nr_sectors"] == 0
    assert result["bytes"] == 8


def test_ignore_unrelated_event():
    line = (
        "worker-123 [001] .... 123.456: "
        "sched_switch: some details"
    )

    assert parse_trace_line(line) is None


def test_ignore_malformed_event():
    line = "this is not a valid Linux trace event"

    assert parse_trace_line(line) is None

def test_parse_bio_queue_read_event():
    line = (
        "dd-12850 [000] ..... 13345.185619: block_bio_queue: "
        "253,0 RA 22374400 + 2400 [dd]"
    )

    result = parse_trace_line(line)

    assert result is not None
    assert result["event"] == "block_bio_queue"
    assert result["pid"] == 12850
    assert result["process"] == "dd"
    assert result["device_major"] == 253
    assert result["device_minor"] == 0
    assert result["rwbs"] == "RA"
    assert result["sector"] == 22374400
    assert result["nr_sectors"] == 2400
    assert result["bytes"] == 2400 * 512