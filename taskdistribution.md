# Five-Person Task Distribution

The repository currently contains the I/O collector, trace parser, basic metrics, workload generator, and unit tests. The remaining work can be divided into five parallel workstreams.

Each teammate should choose one task. Development can begin independently with mock inputs and synthetic traces before the shared interfaces are integrated.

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

**Initial dependency:** Person 1's normalized event contract. Development may start with synthetic events.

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

**Initial dependency:** Person 2's state and candidate schema. Development may start with mocked states.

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

**Initial dependency:** Person 3's action schema. Development may start with mocked actions.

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

**Initial dependency:** All module contracts. Development may start with mocks and synthetic results.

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
- Person 2: synthetic events and feature extractor
- Person 3: RL environment with mocked states
- Person 4: executor with mocked actions
- Person 5: benchmark runner with mocked results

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

The first integrated version should use replayed traces, a mock executor, and then a dry-run executor before actual Linux prefetching is enabled.

## Equal Workload Requirements

Each teammate should provide:

- One independently testable module.
- At least one public interface.
- Unit tests.
- Documentation.
- An executable demo or example.
- One integration contribution.

The existing collector work is the starting foundation for Person 1, but it still requires hardening, normalization, correlation, and integration tests so the workload remains comparable with the other assignments.
