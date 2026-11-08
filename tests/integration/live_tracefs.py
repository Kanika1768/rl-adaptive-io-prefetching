#!/usr/bin/env python3
import argparse
import collections
import json
import os
import select
import signal
import stat
import subprocess
import sys
import tempfile
import time
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
WORKLOAD_SCRIPT = ROOT / "workloads" / "generate_workload.py"
REQUIRED_FIELDS = {
    "schema_version",
    "timestamp_ns",
    "event",
    "pid",
    "process",
    "device",
    "device_major",
    "device_minor",
    "sector",
    "block_address",
    "nr_sectors",
    "size_bytes",
    "rwbs",
    "operation",
    "sequence",
    "workload_id",
    "workload_file",
    "workload_pid",
    "source",
    "request_id",
    "latency_us",
    "file_id",
    "file_offset",
}


def prepare_collector_outputs(output_path):
    output_path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary_output = tempfile.mkstemp(
        prefix=f".{output_path.name}.",
        suffix=output_path.suffix,
        dir=output_path.parent,
    )
    os.fchmod(descriptor, 0o600)
    os.close(descriptor)
    temporary_output = Path(temporary_output)
    temporary_metadata = temporary_output.with_suffix(
        temporary_output.suffix + ".metadata.json"
    )
    descriptor = os.open(
        temporary_metadata,
        os.O_CREAT | os.O_EXCL | os.O_WRONLY,
        0o600,
    )
    os.fchmod(descriptor, 0o600)
    os.close(descriptor)
    return temporary_output, temporary_metadata


def publish_collector_outputs(temporary_output, temporary_metadata, output_path):
    if not temporary_output.is_file() or temporary_metadata.stat().st_size == 0:
        raise RuntimeError("Collector did not produce both output files.")
    for path in (temporary_output, temporary_metadata):
        file_stat = path.stat()
        if (
            file_stat.st_uid != os.getuid()
            or not stat.S_IMODE(file_stat.st_mode) & stat.S_IWUSR
        ):
            raise PermissionError(
                f"Staged collector output is not writable by the invoking user: {path}"
            )
    metadata_path = output_path.with_suffix(output_path.suffix + ".metadata.json")
    os.replace(temporary_output, output_path)
    os.replace(temporary_metadata, metadata_path)
    return metadata_path


def discard_collector_outputs(temporary_output, temporary_metadata):
    temporary_output.unlink(missing_ok=True)
    temporary_metadata.unlink(missing_ok=True)


def build_collector_command(args, output_path=None):
    command = [sys.executable, "-m", "collector.tracefs_collector"]
    if os.geteuid() != 0:
        command = ["sudo", "-n", *command]
    return [
        *command,
        "--duration",
        str(args.duration),
        "--output",
        str(output_path or args.output),
        "--tracefs",
        str(args.tracefs),
        "--workload-id",
        args.workload_id,
        "--workload-file",
        str(args.workload_file),
    ]


def wait_until_collecting(process, timeout):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if process.stdout is None:
            raise RuntimeError("Collector output pipe was not created.")
        ready, _, _ = select.select([process.stdout], [], [], 0.2)
        if not ready:
            if process.poll() is not None:
                raise RuntimeError(
                    f"Collector exited before starting (status {process.returncode})."
                )
            continue
        line = process.stdout.readline()
        if not line:
            if process.poll() is not None:
                raise RuntimeError(
                    f"Collector exited before starting (status {process.returncode})."
                )
            continue
        print(line, end="", flush=True)
        if line.startswith("Collecting block I/O events"):
            return
    raise TimeoutError("Collector did not start within the startup timeout.")


def validate_capture(output_path, workload_id):
    counts = collections.Counter()
    operations = collections.Counter()
    sequences = []
    with output_path.open(encoding="utf-8") as trace:
        for line_number, line in enumerate(trace, start=1):
            try:
                event = json.loads(line)
            except json.JSONDecodeError as error:
                raise ValueError(f"Invalid JSON on line {line_number}: {error}") from error
            missing = REQUIRED_FIELDS - event.keys()
            if missing:
                raise ValueError(
                    f"Line {line_number} is missing normalized fields: "
                    f"{', '.join(sorted(missing))}"
                )
            if event["schema_version"] != 1:
                raise ValueError(f"Unsupported schema version on line {line_number}.")
            if event["workload_id"] != workload_id:
                raise ValueError(f"Unexpected workload_id on line {line_number}.")
            if event["source"] != "linux_tracepoint":
                raise ValueError(f"Unexpected source on line {line_number}.")
            sequences.append(event["sequence"])
            counts[event["event"]] += 1
            operations[event["operation"]] += 1

    if not sequences:
        raise ValueError("No events captured; check workload, tracefs, and permissions.")
    if sequences != list(range(len(sequences))):
        raise ValueError("Sequence numbers are not unique, ordered, and zero-based.")
    return len(sequences), counts, operations


def parse_args():
    parser = argparse.ArgumentParser(
        description="Run a controlled workload while collecting live Linux block I/O."
    )
    parser.add_argument("--duration", type=float, default=20)
    parser.add_argument(
        "--pattern",
        choices=["sequential", "random", "repeated"],
        default="random",
    )
    parser.add_argument(
        "--workload-file",
        type=Path,
        default=Path.home() / "io_test.bin",
    )
    parser.add_argument(
        "--workload-id",
        default=f"live-{int(time.time())}",
    )
    parser.add_argument(
        "--tracefs",
        type=Path,
        default=Path("/sys/kernel/tracing"),
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=ROOT / "data" / "live_io_trace.jsonl",
    )
    args = parser.parse_args()
    if args.duration <= 0:
        parser.error("--duration must be positive")
    if not args.workload_file.is_file():
        parser.error(f"workload file does not exist: {args.workload_file}")
    args.workload_file = args.workload_file.resolve()
    args.tracefs = args.tracefs.resolve()
    args.output = args.output.resolve()
    return args


def main():
    args = parse_args()
    temporary_output, temporary_metadata = prepare_collector_outputs(args.output)
    command = build_collector_command(args, temporary_output)
    collector = None
    workload = None
    collector_status = None
    try:
        collector = subprocess.Popen(
            command,
            cwd=ROOT,
            stdout=subprocess.PIPE,
            text=True,
            bufsize=1,
        )
        wait_until_collecting(collector, timeout=15)
        workload_started_at_ns = time.time_ns()
        workload = subprocess.Popen(
            [
                sys.executable,
                str(WORKLOAD_SCRIPT),
                args.pattern,
                "--file",
                str(args.workload_file),
            ],
            cwd=ROOT,
        )
        print(
            f"Running {args.pattern} workload (PID {workload.pid}) against "
            f"{args.workload_file}",
            flush=True,
        )
        workload_status = workload.wait()
        workload_ended_at_ns = time.time_ns()
        if workload_status != 0:
            raise RuntimeError(f"Workload exited with status {workload_status}.")
        if collector.poll() is None:
            collector.send_signal(signal.SIGINT)
        collector_status = collector.wait(timeout=10)
    except KeyboardInterrupt:
        if workload is not None and workload.poll() is None:
            workload.terminate()
            workload.wait()
        if collector is not None and collector.poll() is None:
            collector.terminate()
            collector.wait(timeout=5)
        return 130
    except (OSError, RuntimeError, TimeoutError, ValueError, subprocess.TimeoutExpired):
        if workload is not None and workload.poll() is None:
            workload.terminate()
            workload.wait()
        if collector is not None and collector.poll() is None:
            collector.terminate()
            collector.wait(timeout=5)
        raise
    finally:
        if collector is not None and collector.stdout is not None:
            collector.stdout.close()

        if temporary_metadata.exists() and temporary_metadata.stat().st_size:
            publish_collector_outputs(
                temporary_output, temporary_metadata, args.output
            )
        else:
            discard_collector_outputs(temporary_output, temporary_metadata)

    if collector_status != 0:
        raise RuntimeError(f"Collector exited with status {collector_status}.")

    count, event_counts, operations = validate_capture(args.output, args.workload_id)
    metadata_path = args.output.with_suffix(args.output.suffix + ".metadata.json")
    metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
    if not (
        metadata["collection_started_at_ns"] <= workload_started_at_ns
        and metadata["collection_ended_at_ns"] >= workload_ended_at_ns
    ):
        raise ValueError(
            "The collection window did not contain the complete workload; "
            "increase --duration and try again."
        )
    metadata["workload_pid"] = workload.pid
    metadata["workload_started_at_ns"] = workload_started_at_ns
    metadata["workload_ended_at_ns"] = workload_ended_at_ns
    metadata["workload_pid_note"] = (
        "Run-level process metadata only; individual events are associated by "
        "collection window, not proven to originate from this process."
    )
    metadata_path.write_text(
        json.dumps(metadata, sort_keys=True, indent=2) + "\n",
        encoding="utf-8",
    )
    print(f"Validated {count} events from {args.output}")
    print(f"Event counts: {dict(sorted(event_counts.items()))}")
    print(f"Operations: {dict(sorted(operations.items()))}")
    print(
        f"Workload ID {args.workload_id!r} labels the collection window; "
        "it does not prove event-level workload attribution."
    )
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (OSError, RuntimeError, TimeoutError, ValueError) as error:
        print(f"Live integration failed: {error}", file=sys.stderr)
        sys.exit(1)
