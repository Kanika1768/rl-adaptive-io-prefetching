"""Metrics for the project's normalized Linux block-I/O trace events.

Input events follow docs/event_schema.md and are typically written as JSONL
by collector/tracefs_collector.py. These are block-layer measurements; they do
not, by themselves, reveal all page-cache hits or prove that a prefetch helped.
"""

import json
import math
from collections import Counter, defaultdict, deque
from pathlib import Path


def _percentile(values, percentile):
    """Return a linearly interpolated percentile, or None for no observations."""
    if not values:
        return None
    ordered = sorted(float(value) for value in values)
    if len(ordered) == 1:
        return ordered[0]
    rank = (len(ordered) - 1) * (percentile / 100.0)
    lower = math.floor(rank)
    upper = math.ceil(rank)
    if lower == upper:
        return ordered[lower]
    weight = rank - lower
    return ordered[lower] * (1 - weight) + ordered[upper] * weight


def calculate_metrics(events, duration):
    """Calculate I/O volume, throughput and observed issue-to-completion latency.

    `duration` must be the measured wall-clock workload duration in seconds for
    best results. When only trace timestamps are available, callers may use the
    trace span, but should document that it is a proxy for workload duration.
    """
    if duration <= 0:
        raise ValueError("Duration must be positive")

    issue_events = [
        event for event in events
        if event.get("event") == "block_rq_issue"
    ]

    read_count = 0
    write_count = 0
    unknown_count = 0
    read_bytes = 0
    write_bytes = 0
    process_counts = Counter()
    pending = defaultdict(deque)
    latencies = []

    for event in events:
        key = (
            event.get("device_major"),
            event.get("device_minor"),
            event.get("sector"),
        )

        if event.get("event") == "block_rq_issue":
            timestamp = float(event.get("timestamp", 0))
            rwbs = str(event.get("rwbs", "")).upper()
            size = max(0, int(event.get("bytes", 0)))

            if "R" in rwbs:
                read_count += 1
                read_bytes += size
            elif "W" in rwbs:
                write_count += 1
                write_bytes += size
            else:
                unknown_count += 1

            process_counts[event.get("process", "unknown")] += 1
            pending[key].append(timestamp)

        elif event.get("event") == "block_rq_complete":
            timestamp = float(event.get("timestamp", 0))
            if pending[key]:
                issue_time = pending[key].popleft()
                latency = timestamp - issue_time
                # A negative latency suggests malformed/out-of-order data.
                if latency >= 0:
                    latencies.append(latency * 1000.0)  # store milliseconds

    total_requests = read_count + write_count
    total_bytes = read_bytes + write_bytes
    latency_count = len(latencies)

    return {
        "duration_seconds": float(duration),
        "total_issue_events": len(issue_events),
        "total_requests": total_requests,
        "unclassified_requests": unknown_count,
        "read_requests": read_count,
        "write_requests": write_count,
        "read_bytes": read_bytes,
        "write_bytes": write_bytes,
        "total_bytes": total_bytes,
        "average_request_size_bytes": (
            total_bytes / total_requests if total_requests else 0
        ),
        "iops": total_requests / duration,
        "read_iops": read_count / duration,
        "write_iops": write_count / duration,
        "throughput_bytes_per_second": total_bytes / duration,
        "read_throughput_bytes_per_second": read_bytes / duration,
        "write_throughput_bytes_per_second": write_bytes / duration,
        "read_write_ratio": (
            read_count / write_count if write_count else None
        ),
        "average_latency_ms": (
            sum(latencies) / latency_count if latency_count else None
        ),
        "median_latency_ms": _percentile(latencies, 50),
        "p95_latency_ms": _percentile(latencies, 95),
        "p99_latency_ms": _percentile(latencies, 99),
        "completed_latency_samples": latency_count,
        "process_request_counts": dict(process_counts),
    }


def load_events(file_path):
    """Load the newline-delimited JSON trace written by the collector."""
    events = []
    with Path(file_path).open("r", encoding="utf-8") as file:
        for line_number, line in enumerate(file, start=1):
            if not line.strip():
                continue
            try:
                event = json.loads(line)
            except json.JSONDecodeError as error:
                raise ValueError(
                    f"Invalid JSON in {file_path} at line {line_number}: {error}"
                ) from error
            if not isinstance(event, dict):
                raise ValueError(
                    f"Expected a JSON object in {file_path} at line {line_number}"
                )
            events.append(event)
    return events


def infer_trace_duration(events, minimum=0.001):
    """Infer a duration proxy from trace timestamps when wall time is missing."""
    timestamps = []
    for event in events:
        try:
            timestamps.append(float(event["timestamp"]))
        except (KeyError, TypeError, ValueError):
            continue
    if not timestamps:
        return 1.0
    return max(max(timestamps) - min(timestamps), minimum)


def main():
    import argparse

    parser = argparse.ArgumentParser(
        description="Calculate metrics for one Linux block-I/O JSONL trace."
    )
    parser.add_argument("input", help="Input trace JSONL path")
    parser.add_argument("--duration", type=float, default=None,
                        help="Measured workload duration in seconds")
    parser.add_argument("--output", default="results/io_metrics.json",
                        help="Output JSON file (default: results/io_metrics.json)")
    args = parser.parse_args()

    events = load_events(args.input)
    duration = args.duration if args.duration is not None else infer_trace_duration(events)
    metrics = calculate_metrics(events, duration)
    metrics["duration_source"] = (
        "measured_wall_clock" if args.duration is not None else "trace_span_estimate"
    )

    output_path = Path(args.output)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(json.dumps(metrics, indent=2), encoding="utf-8")
    print(json.dumps(metrics, indent=2))
    print(f"\nMetrics saved to {output_path}")


if __name__ == "__main__":
    main()
