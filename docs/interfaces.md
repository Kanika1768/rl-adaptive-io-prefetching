# Shared Module Interfaces — Version 1 Proposal

This document records the current handoff expected between the collector,
feature engineering, RL policy, executor and evaluation modules. The values
are versioned because the team should review and freeze the contracts together.

## Collector → Features

Input: one normalized collector event as documented in `event_schema.md`.

The current feature extractor consumes only `READ` events at
`block_rq_issue` by default. Timestamps are nanoseconds in `timestamp_ns`;
`timestamp` is seconds. `block_address` / `sector` are 512-byte sector
addresses. `file_offset` is bytes and must only be populated when reliable
file-level correlation exists. Unavailable `file_id` and `file_offset` values
remain null.

## Features → RL

The version-1 response for each selected read is a `FeatureSnapshot` with:

- `features`: raw workload measurements and units from `docs/features.md`.
- `rl_state`: fixed raw fields plus a normalized state vector.
- `candidates`: ranked file-backed ranges.
- `block_predictions`: non-executable predictions for analysis only.

The executor-facing candidate minimum is:

```json
{
  "file_id": "registered-file-id",
  "offset_bytes": 16384,
  "length_bytes": 4096,
  "confidence": 0.74,
  "reason": "sequential_pattern"
}
```

`offset_bytes` and `length_bytes` are non-negative/positive byte values.
`confidence` is a ranking score in `[0, 1]`, not a calibrated probability.
The feature module emits a file candidate only when both `file_id` and
`file_offset` are known. The RL policy should select a candidate by index or
ID; it should not invent a file path or modify the candidate's target.

The raw state fields and fixed numeric vector (including recent stream read
frequency and current-page access frequency) are specified in
`docs/features.md`. `outstanding_prefetch_bytes` is null at this layer because
only the executor can report outstanding request usage. The integration layer
or RL environment must supply it if the chosen policy requires it.

## RL → Executor

The executor remains responsible for validating a policy action against its
registered-file table, file identity, file length, per-request budget and
outstanding-request budget. A feature candidate is a suggestion, not an
authorization to prefetch.

## Executor → Evaluation / RL feedback

The executor should record the request ID, file ID, offset, length, status and
timestamp. Later outcome instrumentation may add useful/wasted byte measures.
A submitted advisory request must not be treated as proof that data entered the
page cache or was consumed by the application.

## Contract freeze checklist

Before an end-to-end integration is merged, the owning members should agree on:

- Event layer selected (`block_rq_issue` or another single layer).
- Timestamp unit and monotonic-order rule.
- File identity source and file-offset correlation guarantees.
- State fields, vector order and normalization scales.
- Candidate fields, confidence semantics and maximum range limits.
- How outstanding prefetch bytes enter the state.
- Action and execution-result IDs used for delayed outcome association.
