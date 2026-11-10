
# Block I/O Collector Setup Guide

## 1. Requirements

- Linux kernel with tracefs and the `block_bio_queue`, `block_rq_issue`, and
  `block_rq_complete` tracepoints enabled
- Python 3
- Git
- Root or equivalent permissions to enable tracepoints and read `trace_pipe`
- A filesystem mounted at `/sys/kernel/tracing`

The collector has been tested in an Ubuntu ARM64 virtual machine.
Tracepoint presence and printed formats vary by kernel version and
configuration; the collector reports an error if a required tracepoint is
missing.

## 2. Clone the repository

```bash
git clone <REPOSITORY_URL>
cd RL-based-Disk-I-O-prefetching-for-OS
```

Replace `https://github.com/SAUMYADALSANIYA/RL-based-Disk-I-O-prefetching-for-OS` with the actual Git repository URL.

## 3. Create and activate a virtual environment

```bash
python3 -m venv .venv
source .venv/bin/activate
```

Install pytest for running the tests:

```bash
pip install pytest
```

## 4. Check tracefs

```bash
mount | grep tracefs
ls /sys/kernel/tracing/events/block/
```

The default mount is `/sys/kernel/tracing`. On older systems it may be mounted
under `/sys/kernel/debug/tracing`; pass that path with `--tracefs`. If tracefs
is not mounted, an administrator may need to mount it:

```bash
sudo mount -t tracefs tracefs /sys/kernel/tracing
```

## 5. Run unit and mocked tracefs integration tests

From the repository root:

```bash
python3 -m pytest -v
```

These tests do not require Linux tracefs or root privileges. The focused
Person 1 tests can also be run with:

```bash
python3 -m pytest -v \
  tests/test_event_parser.py \
  tests/test_tracefs_collector.py \
  tests/test_generate_workload.py
```

The sample JSONL replay check is:

```bash
python3 -m pytest -v \
  tests/test_tracefs_collector.py::test_sample_trace_is_replayable_jsonl
```

## 6. Run the collector

```bash
sudo .venv/bin/python -m collector.tracefs_collector \
  --duration 15 \
  --workload-id sequential-read-01 \
  --workload-file "$HOME/io_test.bin" \
  --output data/io_trace.jsonl
```

The collector needs root or equivalent tracefs permissions to enable the
tracepoints and read `trace_pipe`. It restores each event's previous enabled
state on normal completion and on SIGINT/SIGTERM. Because these tracepoints
belong to the tracefs mount, coordinate with other tracing tools that may
change the same settings while collection is in progress. The collector also
writes `data/io_trace.jsonl.metadata.json` with collection window timestamps,
workload metadata, counts, and status.

## 7. Inspect the output

Each line in the JSONL output is a separate event:

```bash
head data/io_trace.jsonl
```

## 8. Run a controlled read test

Create a test file on a disk-backed filesystem:

```bash
dd if=/dev/urandom of=~/io_test.bin \
  bs=1M count=256 conv=fdatasync status=progress
```

Run the collector:

```bash
sudo .venv/bin/python -m collector.tracefs_collector \
  --duration 15 \
  --workload-id cold-file-read \
  --output data/disk_read_test.jsonl &
COLLECTOR_PID=$!
sleep 2
```

Hint the kernel to discard cached file pages, then read the file:

```bash
python3 -c "import os; f=open(os.path.expanduser('~/io_test.bin'),'rb'); os.posix_fadvise(f.fileno(),0,0,os.POSIX_FADV_DONTNEED); f.close()"
dd if=~/io_test.bin of=/dev/null bs=1M status=progress
wait $COLLECTOR_PID
```

The workload label is a controlled time-window association. It does not prove
that every captured event came from `dd`, and block-layer events do not provide
the source filename or file offset. The cache-discard hint does not guarantee
a physical disk read on every system.

## 9. Run the Linux live integration script

The script starts the collector, runs the repository's controlled workload
generator, requests graceful collector shutdown when the workload finishes,
validates that the collection window covered the workload, and checks JSONL
schema and sequence values before reporting event/operation counts. `--duration`
is the maximum capture time; increase it if the workload may take longer.
Create the workload file first.
Authenticate sudo once, then run the script as your regular user: only the
collector subprocess uses `sudo`; the workload process remains unprivileged.
The runner stages the JSONL and sidecar as user-owned files, lets the root
collector write those files, then atomically publishes them at the requested
paths. This keeps both final files owned and writable by the invoking user,
including when replacing files from a previous run.

```bash
dd if=/dev/urandom of="$HOME/io_test.bin" \
  bs=1M count=256 conv=fdatasync status=progress
sudo -v
python3 tests/integration/live_tracefs.py \
  --duration 20 \
  --pattern random \
  --workload-file "$HOME/io_test.bin" \
  --workload-id random-read-01 \
  --output /tmp/random-read-01.jsonl
```

The script writes a metadata sidecar named
`/tmp/random-read-01.jsonl.metadata.json`. It records the workload PID as
run-level metadata only. Events are labeled by collection window; background
I/O and kernel worker activity may also appear. The script is Linux-only and
requires the listed tracepoints and tracefs permissions.

## 10. Limitations

- Block-layer events do not directly provide the original filename or file offset.
- Multiple device-mapper layers can report related I/O.
- Background processes may generate block I/O during the controlled workload.
- Block tracepoint names and printed formats vary with kernel version and
  configuration. Collection fails explicitly if any required event is absent
  or tracefs cannot be accessed.
- Some distributions restrict tracefs to root or require tracefs to be mounted
  by an administrator. The collector does not attempt to mount it.
- The collector reads formatted trace lines; malformed or unsupported lines
  are skipped and counted in its warning output.
- The collector does not correlate issue and completion records into request
  latency because the standard formatted lines do not expose a reliable
  request identifier.
- Collection overhead depends on event volume and system load.
- High event volume can overrun kernel tracing buffers before userspace reads
  them. The collector cannot recover dropped records.
