
from processor.metrics import calculate_metrics


def test_read_write_metrics():
    events = [
        {
            "event": "block_rq_issue",
            "rwbs": "R",
            "bytes": 4096,
            "process": "reader",
        },
        {
            "event": "block_rq_issue",
            "rwbs": "W",
            "bytes": 2048,
            "process": "writer",
        },
        {
            "event": "block_rq_complete",
            "rwbs": "R",
            "bytes": 4096,
            "process": "reader",
        },
    ]

    result = calculate_metrics(events, 2)

    assert result["total_requests"] == 2
    assert result["read_requests"] == 1
    assert result["write_requests"] == 1
    assert result["read_bytes"] == 4096
    assert result["write_bytes"] == 2048
    assert result["total_bytes"] == 6144
    assert result["average_request_size_bytes"] == 3072
    assert result["iops"] == 1
    assert result["read_write_ratio"] == 1


def test_empty_events():
    result = calculate_metrics([], 5)

    assert result["total_requests"] == 0
    assert result["total_bytes"] == 0
    assert result["iops"] == 0


def test_invalid_duration():
    try:
        calculate_metrics([], 0)
        assert False, "Expected ValueError"
    except ValueError:
        pass
