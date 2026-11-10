"""Deterministic synthetic read-trace generator for feature tests and demos."""

from __future__ import annotations

import argparse
import json
import random
from pathlib import Path
from typing import Iterable


WORKLOADS = {"sequential", "random", "repeated", "mixed"}


def generate_synthetic_trace(
    workload: str,
    *,
    num_events: int = 64,
    seed: int = 7,
    file_id: str | None = "synthetic-file-001",
    device: str = "8:0",
    block_size_bytes: int = 4096,
    start_timestamp_ns: int = 1_000_000_000,
    interarrival_ns: int = 1_000_000,
) -> list[dict]:
    """Generate READ ``block_rq_issue`` events with a reproducible pattern.

    ``file_id=None`` produces device/block-only events, matching the current
    collector's usual block-level output when file correlation is unavailable.
    """
    if workload not in WORKLOADS:
        raise ValueError(f"workload must be one of {sorted(WORKLOADS)}")
    if num_events < 0:
        raise ValueError("num_events must be non-negative")
    if block_size_bytes <= 0 or interarrival_ns <= 0:
        raise ValueError("block_size_bytes and interarrival_ns must be positive")

    rng = random.Random(seed)
    addresses: list[int] = []
    random_pool = [i * block_size_bytes for i in range(4, 40)]
    repeated_pattern = [0, 1, 2, 1, 2, 1, 2, 0]

    for index in range(num_events):
        if workload == "sequential":
            address = index * block_size_bytes
        elif workload == "random":
            address = rng.choice(random_pool)
        elif workload == "repeated":
            address = repeated_pattern[index % len(repeated_pattern)] * block_size_bytes
        else:  # mixed: sequential phase, random phase, then recurring hot set
            phase_position = index / max(1, num_events)
            if phase_position < 0.34:
                address = index * block_size_bytes
            elif phase_position < 0.67:
                address = rng.choice(random_pool)
            else:
                address = repeated_pattern[index % len(repeated_pattern)] * block_size_bytes
        addresses.append(address)

    events = []
    for index, address in enumerate(addresses):
        event = {
            "schema_version": 1,
            "timestamp_ns": start_timestamp_ns + index * interarrival_ns,
            "timestamp": (start_timestamp_ns + index * interarrival_ns) / 1_000_000_000,
            "event": "block_rq_issue",
            "pid": 4242,
            "process": f"synthetic_{workload}",
            "device": device,
            "device_major": 8,
            "device_minor": 0,
            "operation": "READ",
            "rwbs": "R",
            "block_address": address // 512,
            "sector": address // 512,
            "nr_sectors": block_size_bytes // 512,
            "size_bytes": block_size_bytes,
            "bytes": block_size_bytes,
            "sequence": index,
            "source": "synthetic",
            "request_id": f"synthetic-{index}",
            "latency_us": None,
            "workload_id": workload,
            "file_id": file_id,
            "file_offset": address if file_id is not None else None,
        }
        events.append(event)
    return events


def write_jsonl(events: Iterable[dict], output_path: str | Path) -> Path:
    destination = Path(output_path)
    destination.parent.mkdir(parents=True, exist_ok=True)
    with destination.open("w", encoding="utf-8") as handle:
        for event in events:
            handle.write(json.dumps(event, sort_keys=True) + "\n")
    return destination


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workload", choices=sorted(WORKLOADS), default="mixed")
    parser.add_argument("--events", type=int, default=64)
    parser.add_argument("--seed", type=int, default=7)
    parser.add_argument("--output", default="features/examples/mixed_trace.jsonl")
    parser.add_argument("--device-only", action="store_true",
                        help="omit file_id/file_offset and emit block-level observations")
    args = parser.parse_args()
    events = generate_synthetic_trace(
        args.workload,
        num_events=args.events,
        seed=args.seed,
        file_id=None if args.device_only else "synthetic-file-001",
    )
    print(write_jsonl(events, args.output))


if __name__ == "__main__":
    main()
