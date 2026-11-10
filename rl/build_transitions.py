"""Convert online experiment records into measured RL transitions."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any


def build_transitions(source: str | Path, destination: str | Path) -> int:
    """Write transitions with latency-based rewards from online records."""
    records = [
        json.loads(line)
        for line in Path(source).read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    transitions: list[dict[str, Any]] = []
    for index, record in enumerate(records):
        snapshot = record.get("snapshot")
        if not isinstance(snapshot, dict):
            raise ValueError("online records must contain snapshot objects")
        status = str(record.get("prefetch_status", "NO_PREFETCH")).upper()
        latency_us = max(0.0, float(record.get("demand_latency_us", 0.0)))
        reward = -latency_us / 100.0
        if status in {"REJECTED", "ERROR"}:
            reward -= 1.0
        next_snapshot = records[index + 1].get("snapshot") if index + 1 < len(records) else None
        transitions.append({
            "snapshot": snapshot,
            "action": int(record.get("action", 0)),
            "reward": reward,
            "next_snapshot": next_snapshot,
        })
    target = Path(destination)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(
        "".join(json.dumps(item, sort_keys=True) + "\n" for item in transitions),
        encoding="utf-8",
    )
    return len(transitions)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("destination", type=Path)
    args = parser.parse_args()
    print(f"Wrote {build_transitions(args.source, args.destination)} transitions")


if __name__ == "__main__":
    main()
