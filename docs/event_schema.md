# Block I/O Event Schema

The collector writes one normalized JSON object per line. The current schema
version is `1`. A replayable sample covering all supported tracepoints is
available in
[`tests/fixtures/normalized_trace.jsonl`](../tests/fixtures/normalized_trace.jsonl).

## Event fields

| Field | Requirement | Type | Meaning |
|---|---|---|---|
| `schema_version` | Required | integer | Schema version; currently `1` |
| `timestamp` | Required | number | Kernel trace timestamp in seconds |
| `timestamp_ns` | Required | integer | Kernel trace timestamp converted to nanoseconds |
| `event` | Required | string | `block_bio_queue`, `block_rq_issue`, or `block_rq_complete` |
| `pid` | Required | integer | PID reported in the trace record |
| `process` | Required | string | Task name reported by the kernel |
| `device` | Required | string | Device major/minor in `major:minor` form |
| `device_major` | Required | integer | Device major number |
| `device_minor` | Required | integer | Device minor number |
| `sector` | Required | integer | Starting Linux block-layer sector |
| `block_address` | Required | integer | Same starting sector as `sector` |
| `nr_sectors` | Required | integer | Sector count reported by the tracepoint |
| `size_bytes` | Required | integer | Size in bytes; tracepoint value or derived value |
| `rwbs` | Required | string | Kernel operation flags; may contain multiple flags |
| `operation` | Required | string | `READ`, `WRITE`, or `OTHER`, inferred from `rwbs` |
| `sequence` | Required in collected JSONL | integer | Zero-based event order in this output file |
| `source` | Required | string | `linux_tracepoint` |
| `request_id` | Required, nullable | string or null | Null when tracepoint provides no stable request identity |
| `latency_us` | Required, nullable | number or null | Null unless reliably measured by the tracing source |
| `file_id` | Required, nullable | string or null | Null unless separately correlated |
| `file_offset` | Required, nullable | integer or null | Null unless separately correlated |
| `workload_id` | Optional, nullable | string or null | Operator label for a controlled collection window |
| `workload_file` | Optional, nullable | string or null | Path supplied by the operator for the controlled workload |
| `workload_pid` | Optional, nullable | integer or null | Known controlled workload process PID, not proof of event origin |
| `bytes` | Event-dependent | integer | Tracepoint byte count when present or safely derivable |
| `error` | Completion-only | integer | Completion error status |

`parse_trace_line()` returns `sequence: null` until the collector assigns the
per-file sequence number. Optional workload fields are null when not supplied.

## Time and size conversions

`timestamp` is read from the kernel trace output in seconds. `timestamp_ns` is
that value multiplied by one billion and rounded to the nearest integer; it is
not a wall-clock timestamp.

Block-layer sector addresses and `nr_sectors` use Linux's 512-byte sector
units. When an event provides a `bytes` field, that value is used as
`size_bytes`. For events without a byte count, `size_bytes` is calculated as
`nr_sectors * 512`. This is the kernel block-layer sector convention, not a
claim that every device's logical sector size is 512 bytes. Do not treat
`block_address` as a byte offset; converting it to bytes uses the kernel
512-byte sector unit.

`block_rq_complete` may report zero sectors or a sentinel sector address. Its
size and address are copied or derived from the trace record and do not imply
the original request size or identity.

## Run metadata

Alongside `capture.jsonl`, the collector writes
`capture.jsonl.metadata.json`. It records schema version, collection start/end
wall-clock timestamps in Unix nanoseconds, workload labels, event and skipped
line counts, and collector status. The live integration runner also records
the controlled workload PID there when known. This run-level metadata does not
attribute every event to that PID. Collection window timestamps are separate
from each event's kernel trace timestamp. The live integration runner also
stores its workload start/end wall-clock timestamps to verify that the capture
window covered the complete workload.

## Correlation and limitations

- `workload_id` and `workload_file` are operator-provided collection metadata.
  They describe the test context; they do not prove that a particular event
  came from that file or workload.
- A workload PID is recorded as run metadata when known. PID/process fields in
  block trace records can refer to kernel workers or other tasks and are not
  authoritative file-level attribution.
- These formatted block tracepoints do not expose a unique request pointer or
  request ID. `request_id` therefore remains null. Do not correlate issue and
  completion events by sector alone or report exact latency from that match.
- The tracepoints do not directly identify the original filename, file
  descriptor, or file-relative offset. `file_id` and `file_offset` stay null
  unless another instrumentation source supplies reliable values.
- Device-mapper and other layered block devices may report related I/O more
  than once.
- Background system I/O can appear in the same trace window as the workload.
- Kernel trace buffers can overrun under high event volume; userspace cannot
  reconstruct events dropped by the kernel.
- Tracepoint availability, permissions, and formatted output can vary by
  kernel version and configuration.
