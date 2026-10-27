
import json
from collections import Counter, defaultdict, deque
from pathlib import Path


def calculate_metrics(events, duration):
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
    request_sizes = []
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
            rwbs = event.get("rwbs", "").upper()
            size = max(0, int(event.get("bytes", 0)))

            if "R" in rwbs:
                read_count += 1
                read_bytes += size
                request_sizes.append(size)
            elif "W" in rwbs:
                write_count += 1
                write_bytes += size
                request_sizes.append(size)
            else:
                unknown_count += 1

            process_counts[event.get("process", "unknown")] += 1
            pending[key].append(timestamp)

        elif event.get("event") == "block_rq_complete":
            timestamp = float(event.get("timestamp", 0))

            if pending[key]:
                issue_time = pending[key].popleft()
                latency = timestamp - issue_time

                if latency >= 0:
                    latencies.append(latency)

    total_requests = read_count + write_count
    total_bytes = read_bytes + write_bytes

    return {
        "duration_seconds": duration,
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
        "read_write_ratio": (
            read_count / write_count if write_count else None
        ),
        "average_latency_ms": (
            sum(latencies) * 1000 / len(latencies) if latencies else None
        ),
        "completed_latency_samples": len(latencies),
        "process_request_counts": dict(process_counts),
    }


def load_events(file_path):
    events = []

    with Path(file_path).open("r", encoding="utf-8") as file:
        for line in file:
            if line.strip():
                events.append(json.loads(line))

    return events


def main():
    input_path = "data/io_trace.jsonl"
    output_path = "data/io_metrics.json"

    events = load_events(input_path)

    if events:
        timestamps = [float(event["timestamp"]) for event in events]
        duration = max(timestamps) - min(timestamps)
        duration = max(duration, 0.001)
    else:
        duration = 1.0

    metrics = calculate_metrics(events, duration)

    Path(output_path).parent.mkdir(parents=True, exist_ok=True)

    with open(output_path, "w", encoding="utf-8") as file:
        json.dump(metrics, file, indent=4)

    print(json.dumps(metrics, indent=4))
    print(f"\nMetrics saved to {output_path}")


if __name__ == "__main__":
    main()
