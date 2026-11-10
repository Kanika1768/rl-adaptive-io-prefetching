# Five-Person Task Distribution

The repository currently contains the I/O collector, trace parser, basic metrics, workload generator, and unit tests. The remaining work can be divided into five parallel workstreams.

Each teammate should choose one task. The project data and evaluation must come from real Linux workloads and real Linux tracing. Unit tests may use small fixed fixtures for isolated logic, but fixtures must not be presented as benchmark or experiment data.

## Person 1 — I/O Collection and Access Correlation

**Owns:** `collector/`

### Tasks

- Improve trace collection reliability and shutdown handling.
- Normalize collected events into the shared event schema.
- Add file-level or controlled-workload correlation.
- Track block/request identifiers where possible.
- Provide replayable JSONL traces.
- Add integration tests using controlled workloads.
- Document Linux kernel, permission, and tracing limitations.

### Deliverables

- Stable collector API.
- Sample traces.
- Normalized event schema.
- Collector integration tests.

### How to test

Run the unit and mocked tracefs integration tests from the repository root:

```bash
python3 -m pip install pytest
python3 -m pytest -q tests/test_event_parser.py tests/test_tracefs_collector.py
```

These tests do not need Linux or root access. Validate the checked-in JSONL
sample and inspect the collector options with:

```bash
python3 -m pytest -q tests/test_tracefs_collector.py::test_sample_trace_is_replayable_jsonl
python3 -m collector.tracefs_collector --help
```

For a live capture, use Linux with tracefs mounted and root/equivalent
permissions. First check that the required tracepoints exist:

```bash
ls /sys/kernel/tracing/events/block/{block_bio_queue,block_rq_issue,block_rq_complete}/enable
```

Then collect while reading a test file on a disk-backed filesystem:

```bash
dd if=/dev/zero of=/tmp/collector-test.bin bs=1M count=64 conv=fdatasync
sudo .venv/bin/python -m collector.tracefs_collector \
  --duration 10 \
  --workload-id controlled-read \
  --output /tmp/collector-test.jsonl &
COLLECTOR_PID=$!
sleep 2
dd if=/tmp/collector-test.bin of=/dev/null bs=1M
wait "$COLLECTOR_PID"
```

Check that the capture contains valid normalized JSONL records:

```bash
python3 - <<'PY'
import json

path = "/tmp/collector-test.jsonl"
with open(path, encoding="utf-8") as trace:
    events = [json.loads(line) for line in trace if line.strip()]

required = {"timestamp_ns", "operation", "device", "block_address",
            "size_bytes", "source", "sequence", "workload_id"}
assert events, "No events captured; check tracefs, permissions, and workload."
assert all(required <= event.keys() for event in events)
assert all(event["workload_id"] == "controlled-read" for event in events)
print(f"Validated {len(events)} normalized events")
PY
```

For shutdown testing, start a longer capture and press Ctrl-C; the collector
should exit cleanly and restore each tracepoint's prior enable state. Live
collection is Linux-only; a workload label associates events with a capture
window but does not establish file-level causality.

## Person 2 — Feature Engineering and Prediction

**Owns:** `features/`

### Tasks

- Implement rolling access history.
- Calculate sequentiality, access frequency, recency, reuse distance, inter-arrival time, and working-set size.
- Predict likely next blocks or file ranges.
- Generate ranked prefetch candidates.
- Define feature normalization and missing-value behavior.
- Add deterministic tests for sequential, random, repeated, and mixed workloads.

### Deliverables

- Feature extraction library.
- Candidate prediction/generation module.
- Feature schema documentation.
- Synthetic trace tests.

**Initial dependency:** Person 1's normalized event contract. Feature validation should use real JSONL traces collected on Linux.

## Person 3 — RL Agent and Reward System

**Owns:** `rl/`

### Tasks

- Define the RL state and action space.
- Implement a no-prefetch policy.
- Implement a sequential heuristic baseline.
- Implement an initial RL agent, preferably tabular Q-learning first.
- Calculate rewards using useful prefetched blocks, wasted blocks, demand-read latency, and additional I/O/resource cost.
- Add replayable training and evaluation.
- Make training reproducible with fixed seeds.
- Test invalid states, invalid actions, and reward edge cases.

### Deliverables

- RL environment.
- Agent and inference API.
- Baseline policies.
- Reward implementation.
- Training and evaluation scripts.
- Model configuration or checkpoint format.

**Initial dependency:** Person 2's state and candidate schema. Agent validation should use states generated from real Linux traces.

## Person 4 — Safe Prefetch Executor

**Owns:** `prefetch/`

### Tasks

- Implement file-backed prefetching using `readahead()` or `posix_fadvise(..., POSIX_FADV_WILLNEED)`.
- Support registered files only.
- Validate file identity, offsets, lengths, file boundaries, maximum request size, and outstanding prefetch limits.
- Add duplicate-request suppression.
- Implement dry-run mode.
- Record structured execution results and errors.
- Add tests using temporary files and mocks.
- Document advisory API limitations.

### Deliverables

- Prefetch executor.
- Action validation.
- Dry-run implementation.
- Execution logs.
- Safety tests.

**Initial dependency:** Person 3's action schema. Executor validation must use dedicated real files on Linux, beginning in dry-run mode.

## Person 5 — Benchmarking, Evaluation, and Integration

**Owns:** `evaluation/`

### Tasks

- Build repeatable sequential, random, repeated, and mixed workloads.
- Implement experiment orchestration.
- Compare:
  1. No additional prefetching
  2. Heuristic prefetching
  3. RL prefetching
- Measure total runtime, read latency, median/p95/p99 latency, throughput, cache-hit proxies, useful prefetch ratio, wasted prefetch bytes, additional I/O, and CPU/memory overhead.
- Produce JSON/CSV results and plots.
- Build the end-to-end dry-run pipeline.
- Add integration tests and reproducibility documentation.

### Deliverables

- Benchmark runner.
- Evaluation metrics.
- Result schema.
- Plots and reports.
- End-to-end integration test.
- Reproduction instructions.

**Initial dependency:** All module contracts. Benchmark results must come from controlled real Linux workloads and actual collector/executor runs.

## Shared Interfaces

The following contracts should be agreed upon early and documented in `docs/interfaces.md`:

```text
Collector -> Features
normalized I/O event

Features -> RL
state + ranked candidate prefetch ranges

RL -> Executor
validated prefetch action or NO_PREFETCH

Executor -> Evaluation
execution result with request ID and status

Evaluation -> RL
reward and delayed outcome
```

Important shared fields include:

- Event timestamp units.
- Device and block identifiers.
- File identifier and file-relative offset when available.
- Request size and operation type.
- Candidate range format.
- RL state representation.
- Action limits.
- Execution status values.
- Reward and evaluation-window definitions.

## Parallel Development Plan

### Phase 1 — Independent foundation

All five teammates work in parallel:

- Person 1: collector and event schema
- Person 2: feature extractor validated against collected Linux traces
- Person 3: RL environment validated against states from collected Linux traces
- Person 4: executor tested on a dedicated Linux test file
- Person 5: benchmark runner for controlled Linux experiments

### Phase 2 — Contract freeze

Agree on event fields, units, candidate ranges, state representation, action format, execution results, and reward definition.

### Phase 3 — Integration order

```text
Collector
   ↓
Features and candidate prediction
   ↓
RL action selection
   ↓
Prefetch executor
   ↓
Outcome measurement
   ↓
Reward calculation and evaluation
```

The first integrated version should use real collected Linux traces, then a dry-run executor, before actual prefetching is enabled. Every performance claim must be based on controlled Linux experiments.

## Equal Workload Requirements

Each teammate should provide:

- One independently testable module.
- At least one public interface.
- Unit tests.
- Documentation.
- An executable demo or example.
- One integration contribution.

The existing collector work is the starting foundation for Person 1, but it still requires hardening, normalization, correlation, and integration tests so the workload remains comparable with the other assignments.
