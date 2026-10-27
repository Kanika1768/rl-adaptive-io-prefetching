
import argparse
import json
import os
import select
import sys
import time
from pathlib import Path

from collector.event_parser import parse_trace_line

TRACEFS = Path("/sys/kernel/tracing")
EVENTS = [
    "block_bio_queue",
    "block_rq_issue",
    "block_rq_complete",
]


def write_trace_control(path, value):
    with open(path, "w", encoding="utf-8") as file:
        file.write(value)


def collect_events(duration, output):
    if os.geteuid() != 0:
        print("Run this collector with sudo.")
        return 1

    if not (TRACEFS / "trace_pipe").exists():
        print("tracefs is not available at /sys/kernel/tracing.")
        return 1

    enabled_events = []

    try:
        for event in EVENTS:
            event_path = TRACEFS / "events" / "block" / event / "enable"

            if not event_path.exists():
                raise FileNotFoundError(f"Missing trace event: {event}")

            write_trace_control(event_path, "1")
            enabled_events.append(event)

        output_path = Path(output)
        output_path.parent.mkdir(parents=True, exist_ok=True)

        print(f"Collecting block I/O events for {duration} seconds...")
        print(f"Output: {output_path}")

        count = 0
        end_time = time.monotonic() + duration

        with open(TRACEFS / "trace_pipe", "r", encoding="utf-8") as trace:
            with output_path.open("w", encoding="utf-8") as result_file:
                while time.monotonic() < end_time:
                    remaining = end_time - time.monotonic()
                    readable, _, _ = select.select(
                        [trace], [], [], min(remaining, 0.5)
                    )

                    if not readable:
                        continue

                    line = trace.readline()
                    event = parse_trace_line(line)

                    if event is not None:
                        result_file.write(json.dumps(event) + "\n")
                        result_file.flush()
                        count += 1

        print(f"Collection finished. Captured {count} events.")
        return 0

    except (OSError, ValueError) as error:
        print(f"Collector error: {error}")
        return 1

    finally:
        for event in enabled_events:
            event_path = TRACEFS / "events" / "block" / event / "enable"

            try:
                write_trace_control(event_path, "0")
            except OSError:
                pass


def main():
    parser = argparse.ArgumentParser(
        description="Collect Linux block I/O trace events."
    )
    parser.add_argument(
        "--duration",
        type=int,
        default=10,
        help="Collection duration in seconds.",
    )
    parser.add_argument(
        "--output",
        default="data/io_trace.jsonl",
        help="Output JSONL file path.",
    )
    args = parser.parse_args()

    if args.duration <= 0:
        parser.error("--duration must be positive")

    sys.exit(collect_events(args.duration, args.output))


if __name__ == "__main__":
    main()
