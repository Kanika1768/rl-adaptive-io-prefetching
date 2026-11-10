# Person 2 — Feature Engineering and Workload Modeling

This module converts the repository's normalized collector events into rolling
workload features, a compact RL state, and ranked next-range predictions.

## Scope and safety boundary

- Input is the current collector event schema in `docs/event_schema.md`.
- By default, only `READ` events with `event == "block_rq_issue"` are consumed.
  `block_bio_queue` is deliberately not counted as well, because that could
  double-count the same I/O at two trace layers. Writes and completions are
  ignored by feature extraction.
- Histories are isolated by `file_id` when both `file_id` and `file_offset`
  are present. Otherwise, observations are grouped by block device and use
  device-level sector addresses.
- Linux block addresses are 512-byte sector numbers. File offsets and candidate
  offsets are byte offsets.
- Block-only predictions are diagnostic. They are marked `executable: false`
  and are **not** candidate actions for the current file-backed executor.
- A file prefetch candidate is emitted only when a trusted `file_id` and
  `file_offset` are available. The executor must still resolve the registered
  file and independently validate its identity, bounds and request limits.
  A workload label or `workload_file` string is not treated as proof of file
  attribution.

## Quick start

From the repository root:

```bash
# Generate a deterministic synthetic mixed workload.
python -m features.synthetic --workload mixed --events 64 --seed 7 \
  --output features/examples/mixed_trace.jsonl

# Replay any normalized collector JSONL trace.
python -m features.replay tests/fixtures/normalized_trace.jsonl \
  --output results/features/replay.jsonl

# Run the Person 2 tests.
python -m pytest -q tests/test_features.py
```

The synthetic generator supports `sequential`, `random`, `repeated` and `mixed`
patterns. A fixed seed produces identical random and mixed traces.

## Python API

```python
from features import FeatureExtractor
from features.synthetic import generate_synthetic_trace

trace = generate_synthetic_trace("sequential", num_events=32, seed=7)
extractor = FeatureExtractor(
    history_window_seconds=10.0,
    max_history=256,
    page_size=4096,
    max_candidates=4,
)
snapshots = extractor.extract(trace)

latest = snapshots[-1]
print(latest.features)
print(latest.rl_state)
print(latest.candidates)
```

For online/streaming use, call `extractor.observe(event)` for each event in
nondecreasing timestamp order. `extractor.extract(events)` sorts a replay by
`timestamp_ns` (or `timestamp`) and resets history by default. Set
`sort_events=False` for an already ordered stream.

## Feature schema and semantics

All values below are computed after the current read event has been added to
the stream's active history.

| Feature | Type / unit | Definition |
|---|---|---|
| `sequentiality` | float, 0–1 | Fraction of adjacent accesses in the active window where the next access starts exactly at the previous access end. |
| `sequential_transitions` | integer | Number of contiguous adjacent transitions in the active window. |
| `transition_count` | integer | Number of adjacent access pairs in the active window. |
| `sequential_run_length` | integer | Number of immediately trailing contiguous transitions. |
| `recent_read_frequency` | integer | Number of selected read requests in the rolling time/count window, including the current request. |
| `current_page_frequency` | integer | Number of accesses to the current starting page in the active history, including the current access. |
| `recent_read_frequency_per_second` | float or null, requests/s | Active-window requests divided by the elapsed timestamp span; null for a single timestamp. |
| `recency_ms` | float or null, milliseconds | Time since the previous request to the same starting page; null when not reused in the active history. |
| `reuse_distance_pages` | integer or null, pages | Number of distinct pages touched between the prior reference to the current starting page and this reference; null on first use in the active history. |
| `interarrival_ms` | float or null, milliseconds | Time since the immediately preceding request in the same stream. |
| `mean_interarrival_ms` | float or null, milliseconds | Mean interval between adjacent requests in the active history. |
| `working_set_pages` | integer, pages | Number of distinct page-sized units touched by ranges in the active history. |
| `estimated_working_set_bytes` | integer, bytes | `working_set_pages * page_size`; a recent access-footprint estimate, not measured resident memory. |
| `access_size_bytes` | integer, bytes | Size of the current request. |

The default page size is 4096 bytes. The time window defaults to 10 seconds
and history is capped at 256 requests. Both are configurable. Empty or
unavailable measurements use `null` in the raw feature schema; they are not
silently converted to a real zero.

### Stream identity and address interpretation

A stream key is `file:<file_id>` only when both file identity and file-relative
offset are present. Otherwise it is `device:<device>`, with the collector's
512-byte sector address converted to bytes for internal calculations. Streams
are never mixed across files or devices.

The block tracepoint schema can leave `file_id` and `file_offset` null. In that
case feature statistics and block predictions can still be produced, but a
file-backed prefetch candidate cannot safely be constructed from a physical
block address alone.

## Candidate prediction

Candidate generation uses three deterministic signals:

1. **Sequential continuation:** after at least two contiguous transitions,
   predict ranges immediately following the latest access. Confidence is a
   bounded heuristic ranking score.
2. **Fixed stride:** when the last two address deltas match and are positive,
   predict the next address at the same stride.
3. **Repeated transition:** count page-to-page transitions in the active
   history and rank known successors of the current page by observed frequency.

The final candidate list is deduplicated and sorted by descending confidence,
then offset. At most `max_candidates` are returned. Candidate confidence is a
ranking score in `[0, 1]`, **not** a calibrated probability. Candidate length,
maximum candidates, page size, sequential-run threshold and optional registered
file sizes are configurable.

File candidates use this handoff shape:

```json
{
  "candidate_id": "file-001:16384:4096",
  "file_id": "file-001",
  "offset_bytes": 16384,
  "length_bytes": 4096,
  "confidence": 0.74,
  "reason": "sequential_pattern",
  "rank": 1
}
```

`candidate_id` and `rank` are metadata. The required executor-facing fields
remain `file_id`, `offset_bytes` and `length_bytes`. The executor is the final
safety boundary; feature generation does not authorize or execute I/O.

If a known file size is supplied to `FeatureExtractor(file_sizes=...)`,
candidates outside the file are dropped and the final candidate is clipped to
the remaining file bytes. If file size is unknown, range validation remains
the executor's responsibility.

For block-only observations, the module emits a separate `block_predictions`
list with a device, sector address and `executable: false`. This is for pattern
analysis and must not be passed to the current file-backed executor.

## RL state representation — version 1

`FeatureSnapshot.rl_state` exposes the raw fields that match the preliminary
state in the main README, plus recency, reuse distance and candidate count:

| Field | Type / unit | Missing-value rule |
|---|---|---|
| `sequentiality` | float, 0–1 | Always numeric; 0 when there are no adjacent pairs. |
| `recent_read_frequency` | integer, requests | Always numeric; count in the active history. |
| `current_page_frequency` | integer, requests | Always numeric; repeat count for the current page in the active history. |
| `mean_interarrival_ms` | float or null | Null if fewer than two requests. |
| `estimated_working_set_bytes` | integer, bytes | Always numeric; at least one touched page for a valid request. |
| `recency_ms` | float or null | Null when no prior access to the current page exists in the active history. |
| `reuse_distance_pages` | integer or null | Null when no prior access to the current page exists in the active history. |
| `outstanding_prefetch_bytes` | null | Not observable by this module; integration / RL runtime supplies it. |
| `candidate_count` | integer | Count of file-backed executor candidates, not block diagnostics. |

For a stable numeric policy input, the state also includes `normalized` and
`state_vector`. The vector order is fixed by `STATE_VECTOR_ORDER`:

```text
sequentiality, read_frequency, page_frequency, recency, reuse_distance,
interarrival, working_set, candidate_count, recency_missing, reuse_distance_missing,
interarrival_missing
```

Every vector element is finite and in `[0, 1]`. Continuous features are
normalized by configurable fixed scales (defaults in
`NormalizationConfig`), including a separate fixed scale for current-page
frequency, then clipped. For a missing raw measurement, its
normalized value is `0.0` and the corresponding `*_missing` mask is `1.0`.
This distinguishes an unavailable value from an observed zero. The raw value
remains `null`. Normalization uses fixed scales rather than fitting on a full
trace, so a future trace cannot leak information into an earlier state.

**Coordination with Person 3:** this state schema is a proposed version-1
handoff. Agree on the exact feature order and whether the RL agent consumes the
raw dictionary or `state_vector` before freezing the shared interface. The
feature module does not include `outstanding_prefetch_bytes` as a fabricated
zero.

## Replay behavior and limitations

- `block_rq_issue` is the default event layer. If a source has only
  `block_bio_queue`, configure `preferred_event="block_bio_queue"`; do not mix
  both layers in one feature history.
- Replay sorts by timestamp and sequence. Streaming `observe()` expects
  nondecreasing timestamps per stream and raises on an out-of-order event.
- Reuse distance and working set use configurable page-sized units, not
  storage-device physical pages.
- Block-address predictions are not file-offset predictions.
- A trace with no file correlation will not yield file-executor candidates.
- Workload labels and process names are not treated as file-level correlation.
- The extractor is deterministic and uses only current/past observations.
  It does not inspect future events to form a state or candidate.
