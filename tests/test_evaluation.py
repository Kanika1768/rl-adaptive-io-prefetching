import csv
import json
from pathlib import Path

import pytest

from evaluation.benchmark import evaluate_rows, load_prefetch_metrics, load_manifest, run_benchmark
from processor.metrics import calculate_metrics, infer_trace_duration


def _events(latencies_ms=(10, 20)):
    events = []
    for index, latency_ms in enumerate(latencies_ms):
        sector = 100 + index * 8
        start = 1.0 + index * 0.05
        events.append({
            "timestamp": start,
            "event": "block_rq_issue",
            "device_major": 8,
            "device_minor": 0,
            "sector": sector,
            "rwbs": "R",
            "bytes": 4096,
            "process": "pytest-reader",
        })
        events.append({
            "timestamp": start + latency_ms / 1000,
            "event": "block_rq_complete",
            "device_major": 8,
            "device_minor": 0,
            "sector": sector,
            "rwbs": "R",
            "nr_sectors": 8,
            "process": "pytest-reader",
        })
    return events


def _write_jsonl(path, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as stream:
        for row in rows:
            stream.write(json.dumps(row) + "\n")


def test_metrics_include_latency_percentiles_and_throughput():
    events = _events((10, 20, 30))
    result = calculate_metrics(events, duration=2)
    assert result["total_requests"] == 3
    assert result["completed_latency_samples"] == 3
    assert result["average_latency_ms"] == pytest.approx(20)
    assert result["median_latency_ms"] == pytest.approx(20)
    assert result["p95_latency_ms"] == pytest.approx(29)
    assert result["p99_latency_ms"] == pytest.approx(29.8)
    assert result["throughput_bytes_per_second"] == pytest.approx(6144)


def test_infer_trace_duration_has_floor_for_single_timestamp():
    assert infer_trace_duration([{"timestamp": 2.0}]) == pytest.approx(0.001)
    assert infer_trace_duration([]) == pytest.approx(1.0)


def test_prefetch_log_counts_only_submitted_bytes_and_never_assumes_usefulness(tmp_path):
    log = tmp_path / "prefetch.jsonl"
    _write_jsonl(log, [
        {"request_id": "p1", "status": "SUBMITTED", "length_bytes": 4096},
        {"request_id": "p2", "status": "REJECTED", "length_bytes": 8192},
        {"request_id": "p3", "status": "DRY_RUN", "length_bytes": 1024},
    ])
    result = load_prefetch_metrics(log)
    assert result["prefetch_requests"] == 3
    assert result["prefetch_submitted_requests"] == 1
    assert result["prefetch_submitted_bytes"] == 4096
    assert result["prefetch_rejected_requests"] == 1
    assert result["prefetch_dry_run_requests"] == 1
    assert result["useful_prefetch_bytes"] is None
    assert result["wasted_prefetch_bytes"] is None


def test_manifest_and_benchmark_output_use_existing_trace_format(tmp_path):
    traces = tmp_path / "traces"
    baseline = traces / "baseline.jsonl"
    heuristic = traces / "heuristic.jsonl"
    rl = traces / "rl.jsonl"
    _write_jsonl(baseline, _events((20, 30)))
    _write_jsonl(heuristic, _events((15, 20)))
    _write_jsonl(rl, _events((10, 12)))

    manifest = tmp_path / "manifest.csv"
    with manifest.open("w", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(stream, fieldnames=[
            "workload", "strategy", "trial", "trace_path", "duration_seconds", "prefetch_log_path"
        ])
        writer.writeheader()
        writer.writerows([
            {"workload": "seq", "strategy": "no_prefetch", "trial": "1", "trace_path": "traces/baseline.jsonl", "duration_seconds": "1", "prefetch_log_path": ""},
            {"workload": "seq", "strategy": "heuristic", "trial": "1", "trace_path": "traces/heuristic.jsonl", "duration_seconds": "1", "prefetch_log_path": ""},
            {"workload": "seq", "strategy": "rl", "trial": "1", "trace_path": "traces/rl.jsonl", "duration_seconds": "1", "prefetch_log_path": ""},
        ])

    loaded = load_manifest(manifest)
    per_run, summary = evaluate_rows(loaded)
    assert len(per_run) == 3
    assert len(summary) == 3
    rl_summary = next(row for row in summary if row["strategy"] == "rl")
    assert rl_summary["latency_reduction_vs_no_prefetch_pct"] > 0

    out_dir = tmp_path / "out"
    report = run_benchmark(manifest, out_dir)
    assert report["run_count"] == 3
    assert (out_dir / "per_run_results.csv").is_file()
    assert (out_dir / "summary_results.csv").is_file()
    assert (out_dir / "benchmark_report.json").is_file()


def test_manifest_rejects_unknown_strategy(tmp_path):
    trace = tmp_path / "trace.jsonl"
    _write_jsonl(trace, _events())
    manifest = tmp_path / "manifest.csv"
    manifest.write_text(
        "workload,strategy,trial,trace_path\nseq,magic,1,trace.jsonl\n",
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="strategy must be one of"):
        load_manifest(manifest)
