
# Block I/O Collector Setup Guide

## 1. Requirements

- Linux operating system with block I/O tracepoints enabled
- Python 3
- Git
- Root or equivalent permissions to access tracefs
- A filesystem mounted at `/sys/kernel/tracing`

The collector has been tested in an Ubuntu ARM64 virtual machine.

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

If tracefs is not mounted, an administrator may need to mount it:

```bash
sudo mount -t tracefs tracefs /sys/kernel/tracing
```

## 5. Run the tests

From the repository root:

```bash
python3 -m pytest -v
```

## 6. Run the collector

```bash
sudo .venv/bin/python -m collector.tracefs_collector \
  --duration 15 \
  --output data/io_trace.jsonl
```

The collector needs elevated permissions to enable the tracepoints and read tracefs.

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

The cache-discard hint does not guarantee a physical disk read on every system.

## 9. Limitations

- Block-layer events do not directly provide the original filename or file offset.
- Multiple device-mapper layers can report related I/O.
- Kernel tracepoint formats and permissions may vary.
- Collection overhead depends on event volume and system load.
- The collector records events it can parse; unsupported or malformed trace lines may be skipped.
