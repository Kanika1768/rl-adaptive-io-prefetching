# Block I/O Event Schema

## Overview

The collector records Linux block I/O trace events and exports
each parsed event as one JSON object per line (JSONL).

## Event types

- `block_bio_queue`: A block I/O operation is queued.
- `block_rq_issue`: A block request is issued.
- `block_rq_complete`: A block request completes.

## Fields

| Field | Type | Description |
|---|---|---|
| timestamp | number | Kernel trace timestamp in seconds |
| event | string | Trace event type |
| pid | integer | PID reported in the trace record |
| process | string | Process or task name reported by the kernel |
| device_major | integer | Major device number |
| device_minor | integer | Minor device number |
| rwbs | string | Kernel operation flags |
| sector | integer | Starting block sector |
| nr_sectors | integer | Number of sectors represented |
| bytes | integer | Request size in bytes, when provided |
| error | integer | Completion error status, when provided |

## Notes and limitations

- Fields such as `bytes` and `error` depend on the event type.
- `rwbs` can contain multiple flags, not just R or W.
- Device-mapper layers may report related I/O more than once.
- Block-layer events do not directly identify the original filename
  or application file offset.
- PID and process name identify the task reported by the tracepoint;
  they do not always identify the original application responsible
  for the I/O.
- Missing fields are not inferred from unrelated information.
- The timestamp is a kernel trace timestamp, not a calendar date.