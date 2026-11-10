import argparse
import json
import os
import select
import signal
import sys
import threading
import time
from pathlib import Path
from typing import Any, Dict, Optional, Union

from collector.event_parser import parse_trace_line

TRACEFS = Path("/sys/kernel/tracing")
EVENTS = [
    "block_bio_queue",
    "block_rq_issue",
    "block_rq_complete",
]


def write_trace_control(path: Union[str, Path], value: str) -> None:
    with path.open("w", encoding="utf-8") as file:
        file.write(value)


def collect_events(
    duration: float,
    output: Union[str, Path],
    *,
    tracefs: Union[str, Path] = TRACEFS,
    workload_id: Optional[str] = None,
    stop_event: Optional[threading.Event] = None,
    workload_file: Optional[Union[str, Path]] = None,
    workload_pid: Optional[int] = None,
) -> int:
    if duration <= 0:
        raise ValueError("duration must be positive")
    if workload_id is not None and not workload_id.strip():
        raise ValueError("workload_id must not be empty")
    if workload_pid is not None and workload_pid <= 0:
        raise ValueError("workload_pid must be positive")
    if os.geteuid() != 0:
        print("Run this collector with sudo.", file=sys.stderr)
        return 1

    tracefs_path = Path(tracefs)
    trace_pipe = tracefs_path / "trace_pipe"
    if not trace_pipe.exists():
        print(f"tracefs is not available at {tracefs_path}.", file=sys.stderr)
        return 1

    output_path = Path(output)
    metadata_path = output_path.with_suffix(output_path.suffix + ".metadata.json")
    saved_states = {}
    trace_fd = None
    status = 0
    count = 0
    skipped_lines = 0
    buffer = b""
    collection_started_at_ns = None
    collection_ended_at_ns = None
    stop_event = stop_event or threading.Event()

    try:
        output_path.parent.mkdir(parents=True, exist_ok=True)
        with output_path.open("w", encoding="utf-8") as result_file:
            trace_fd = os.open(trace_pipe, os.O_RDONLY | os.O_NONBLOCK)

            for event_name in EVENTS:
                event_path = (
                    tracefs_path / "events" / "block" / event_name / "enable"
                )
                if not event_path.exists():
                    raise FileNotFoundError(f"Missing trace event: {event_name}")

                previous_state = event_path.read_text(encoding="utf-8").strip()
                if previous_state not in {"0", "1"}:
                    raise ValueError(
                        f"Unexpected enable state for {event_name}: "
                        f"{previous_state!r}"
                    )
                saved_states[event_path] = previous_state
                write_trace_control(event_path, "1")

            print(f"Collecting block I/O events for {duration} seconds...", flush=True)
            print(f"Output: {output_path}")
            collection_started_at_ns = time.time_ns()
            deadline = time.monotonic() + duration

            def write_line(raw_line: bytes) -> None:
                nonlocal count, skipped_lines
                event = parse_trace_line(raw_line.decode("utf-8", errors="replace"))
                if event is None:
                    skipped_lines += 1
                    return

                event["sequence"] = count
                if workload_id is not None:
                    event["workload_id"] = workload_id
                if workload_file is not None:
                    event["workload_file"] = str(workload_file)
                if workload_pid is not None:
                    event["workload_pid"] = workload_pid
                result_file.write(
                    json.dumps(event, sort_keys=True, separators=(",", ":")) + "\n"
                )
                result_file.flush()
                count += 1

            while not stop_event.is_set():
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    break

                readable, _, _ = select.select([trace_fd], [], [], min(remaining, 0.5))
                if not readable:
                    continue

                try:
                    chunk = os.read(trace_fd, 65536)
                except BlockingIOError:
                    continue
                if not chunk:
                    break

                buffer += chunk
                while b"\n" in buffer:
                    raw_line, buffer = buffer.split(b"\n", 1)
                    if raw_line:
                        write_line(raw_line)

            if buffer.strip():
                write_line(buffer)
            result_file.flush()
            print(f"Collection finished. Captured {count} events.")
            if skipped_lines:
                print(
                    f"Skipped {skipped_lines} unrecognized or malformed trace lines.",
                    file=sys.stderr,
                )
    except (OSError, ValueError) as error:
        print(f"Collector error: {error}", file=sys.stderr)
        status = 1
    finally:
        collection_ended_at_ns = time.time_ns()
        if trace_fd is not None:
            try:
                os.close(trace_fd)
            except OSError as error:
                print(f"Collector error closing trace_pipe: {error}", file=sys.stderr)
                status = 1

        for event_path, previous_state in saved_states.items():
            try:
                write_trace_control(event_path, previous_state)
            except OSError as error:
                print(
                    f"Collector error restoring {event_path}: {error}",
                    file=sys.stderr,
                )
                status = 1

        metadata: Dict[str, Any] = {
            "schema_version": 1,
            "collection_started_at_ns": collection_started_at_ns,
            "collection_ended_at_ns": collection_ended_at_ns,
            "workload_id": workload_id,
            "workload_file": str(workload_file) if workload_file is not None else None,
            "workload_pid": workload_pid,
            "event_count": count,
            "skipped_line_count": skipped_lines,
            "status": status,
        }
        try:
            metadata_path.parent.mkdir(parents=True, exist_ok=True)
            metadata_path.write_text(
                json.dumps(metadata, sort_keys=True, indent=2) + "\n",
                encoding="utf-8",
            )
        except OSError as error:
            print(f"Collector error writing {metadata_path}: {error}", file=sys.stderr)
            status = 1

    return status


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Collect Linux block I/O trace events."
    )
    parser.add_argument(
        "--duration",
        type=float,
        default=10,
        help="Collection duration in seconds.",
    )
    parser.add_argument(
        "--output",
        default="data/io_trace.jsonl",
        help="Output JSONL file path.",
    )
    parser.add_argument(
        "--tracefs",
        default=str(TRACEFS),
        help="Tracefs mount path (default: /sys/kernel/tracing).",
    )
    parser.add_argument(
        "--workload-id",
        help="Label events collected during a controlled workload.",
    )
    parser.add_argument(
        "--workload-file",
        help="Path to the controlled workload's file, if known.",
    )
    parser.add_argument(
        "--workload-pid",
        type=int,
        help="PID of the controlled workload process, if known.",
    )
    args = parser.parse_args()

    if args.duration <= 0:
        parser.error("--duration must be positive")
    if args.workload_id is not None and not args.workload_id.strip():
        parser.error("--workload-id must not be empty")
    if args.workload_pid is not None and args.workload_pid <= 0:
        parser.error("--workload-pid must be positive")

    stop_event = threading.Event()

    def request_shutdown(_signal_number, _frame) -> None:
        stop_event.set()

    previous_handlers = {
        signal_number: signal.signal(signal_number, request_shutdown)
        for signal_number in (signal.SIGINT, signal.SIGTERM)
    }
    try:
        status = collect_events(
            args.duration,
            args.output,
            tracefs=args.tracefs,
            workload_id=args.workload_id,
            stop_event=stop_event,
            workload_file=args.workload_file,
            workload_pid=args.workload_pid,
        )
    finally:
        for signal_number, previous_handler in previous_handlers.items():
            signal.signal(signal_number, previous_handler)

    sys.exit(status)


if __name__ == "__main__":
    main()
