import json

from integration.pipeline import run_trace_pipeline


def test_pipeline_replays_trace_and_writes_decisions(tmp_path):
    trace = tmp_path / "trace.jsonl"
    trace.write_text(
        json.dumps({
            "timestamp_ns": 1,
            "event": "block_rq_issue",
            "operation": "READ",
            "device": "8:0",
            "block_address": 10,
            "size_bytes": 4096,
        }) + "\n",
        encoding="utf-8",
    )
    decisions = tmp_path / "decisions.jsonl"
    prefetch = tmp_path / "prefetch.jsonl"

    result = run_trace_pipeline(
        trace,
        policy="no_prefetch",
        decision_log_path=decisions,
        prefetch_log_path=prefetch,
    )

    assert result.snapshot_count == 1
    assert result.selected_count == 0
    record = json.loads(decisions.read_text(encoding="utf-8"))
    assert record["action"] == 0
    assert prefetch.read_text(encoding="utf-8") == ""


def test_pipeline_executes_registered_file_candidate_in_dry_run(tmp_path):
    target = tmp_path / "target.bin"
    target.write_bytes(b"x" * 16384)
    trace = tmp_path / "trace.jsonl"
    events = []
    for index in range(3):
        events.append({
            "timestamp_ns": index + 1,
            "event": "block_rq_issue",
            "operation": "READ",
            "device": "8:0",
            "block_address": index * 8,
            "size_bytes": 4096,
            "file_id": "target",
            "file_offset": index * 4096,
        })
    trace.write_text("\n".join(json.dumps(event) for event in events) + "\n", encoding="utf-8")
    log = tmp_path / "prefetch.jsonl"

    result = run_trace_pipeline(
        trace,
        policy="heuristic",
        registered_files={"target": target},
        prefetch_log_path=log,
    )

    assert result.selected_count == 1
    entries = [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()]
    assert len(entries) == 1
    assert entries[0]["status"] == "DRY_RUN"
