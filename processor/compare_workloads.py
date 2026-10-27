
import json
from collections import Counter
from pathlib import Path


DATA_DIR = Path(__file__).resolve().parent.parent / "data"

WORKLOADS = {
    "Sequential": "sequential_test.jsonl",
    "Random": "random_test.jsonl",
    "Repeated": "repeated_test.jsonl",
}


def load_events(filename):
    path = DATA_DIR / filename

    with path.open("r") as file:
        return [json.loads(line) for line in file if line.strip()]


def main():
    for workload, filename in WORKLOADS.items():
        events = load_events(filename)
        counts = Counter(event["event"] for event in events)
        read_events = sum(
            "R" in event.get("rwbs", "")
            for event in events
        )

        print(f"\n{workload} workload")
        print("-" * 30)
        print(f"Total events: {len(events)}")
        print(f"Bio queue events: {counts['block_bio_queue']}")
        print(f"Request issue events: {counts['block_rq_issue']}")
        print(f"Request completion events: {counts['block_rq_complete']}")
        print(f"Read-related events: {read_events}")


if __name__ == "__main__":
    main()
