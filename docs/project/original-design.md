# Reinforcement Learning-Based Disk I/O Prefetching for Linux

An adaptive Linux disk I/O prefetching system that uses real-time I/O observations and Reinforcement Learning (RL) to anticipate future file reads, prefetch data before it is requested, and evaluate whether doing so improves storage performance.

## 1. Project Overview

### Problem Statement

Applications frequently access files in predictable patterns. For example, they may read sequential blocks, repeatedly access similar regions, or revisit previously accessed data.

Operating systems and storage devices already perform some forms of caching and prefetching. However, fixed prefetching strategies may perform poorly when workloads change or contain unpredictable access patterns.

This project aims to develop a Linux-based prototype that:

1. Collects real-time I/O observations from a running Linux system.
2. Extracts recent access patterns and workload features.
3. Uses a Reinforcement Learning agent to choose prefetch actions.
4. Executes prefetch requests through supported Linux interfaces.
5. Measures whether prefetching improves demand-read latency and overall performance.
6. Adapts its policy based on observed outcomes and measured rewards.

### Primary Objective

Build and evaluate a working prototype of an RL-driven prefetching system using real Linux I/O data.

The project will compare RL-based prefetching against appropriate baseline approaches rather than assuming that RL will automatically outperform them.

### Initial Scope

The first version will focus on **file-backed read prefetching in Linux**, using real-time I/O tracing and controlled workloads.

The initial implementation will not attempt to replace the Linux page cache, modify the kernel, or inject arbitrary physical disk blocks directly into the page cache.

### Target Platform

- Operating system: Linux
- Implementation language: Python for orchestration, feature engineering, RL and evaluation
- Optional low-level components: C, eBPF and BCC
- RL framework: PyTorch or a simpler custom implementation
- Benchmarking: fio and custom workload generators
- Version control: Git and GitHub

The project should work on a dedicated Linux machine or Linux virtual machine. Development on macOS or Windows may be used for platform-independent components, but real kernel tracing and prefetch execution must be validated on Linux.

---

## 2. Core System Architecture

The system consists of five independently developed modules.

```text
                Linux Applications
                        |
                        v
            +------------------------+
            | 1. I/O Data Collector  |
            | eBPF / Linux Tracepoints|
            +------------------------+
                        |
                        v
            +------------------------+
            | 2. Feature Engineering |
            | Access History + State |
            +------------------------+
                        |
                        v
            +------------------------+
            | 3. RL Decision Engine  |
            | Policy + Reward Learning|
            +------------------------+
                        |
                        v
            +------------------------+
            | 4. Prefetch Executor   |
            | Linux File APIs        |
            +------------------------+
                        |
                        v
            +------------------------+
            | OS Page Cache / Storage|
            +------------------------+
                        |
                        v
            +------------------------+
            | 5. Evaluation Engine   |
            | Metrics + Baselines    |
            +------------------------+
                        |
                        v
              Reward / Feedback
                        |
                        +-----> RL Agent
```

The evaluation engine operates alongside the pipeline. It measures outcomes and supplies reward feedback to the RL agent.

The collector and executor must also provide enough information to associate observed reads, prefetch requests and subsequent demand accesses.

### End-to-End Workflow

1. A workload performs file I/O on Linux.
2. The collector observes relevant I/O events.
3. The feature module updates its rolling access history.
4. Candidate file ranges and the current RL state are constructed.
5. The RL agent selects a prefetch action.
6. The executor optionally performs the requested prefetch.
7. Subsequent accesses and resource consumption are observed.
8. The evaluator estimates usefulness, latency impact and overhead.
9. The reward is supplied to the learning algorithm.
10. Performance is compared with baseline strategies.

The initial version may run the policy in evaluation mode using a previously trained model. Online learning should be enabled only after the reward pipeline is validated.

---

## 3. Team Structure and Ownership

Each team member owns one module. Members should work independently using synthetic data, mocks or replayed traces until integration is ready.

### Member 1 — Real-Time I/O Collection

**Module:** `src/collector/`

Responsibilities:

- Investigate Linux block-I/O tracepoints and eBPF/BCC or bpftrace.
- Capture timestamps, device identifiers, operation types, request sizes and block addresses where available.
- Capture process identifiers and request completion information where supported.
- Investigate the relationship between observed block I/O and file-level accesses.
- Export structured events as JSONL or through a streaming interface.
- Test sequential, random and repeated-read workloads.
- Document kernel requirements, permissions, overhead and limitations.

Deliverables:

- Working collector.
- Sample event logs.
- Event schema documentation.
- Installation and execution instructions.
- Tests using controlled I/O workloads.

**Acceptance criteria:** The collector observes real Linux I/O activity and produces timestamped, structured events.

Important: Block-layer tracing does not automatically provide the original file descriptor, filename or file offset. File-level correlation requires additional instrumentation or a controlled workload with known file accesses.

### Member 2 — Feature Engineering and Workload Modeling

**Module:** `src/features/`

Responsibilities:

- Define and validate the normalized input event schema.
- Maintain a rolling history of recent accesses.
- Extract sequential access patterns, access frequency, reuse information and inter-arrival times.
- Estimate working-set size and other relevant workload characteristics.
- Generate candidate file ranges for prefetching.
- Define the initial RL state representation in collaboration with Member 3.
- Build a trace-replay environment for testing without live kernel tracing.

Deliverables:

- Python feature extraction library.
- Synthetic workload generator or sample traces.
- Candidate generation logic.
- State representation specification.
- Unit tests and examples.

**Acceptance criteria:** Given a sequence of events, the module reproducibly generates features, candidate ranges and a documented RL state.

### Member 3 — Reinforcement Learning Agent

**Module:** `src/rl/`

Responsibilities:

- Define the state, action space, reward function and episode boundaries.
- Implement a no-prefetch policy and a simple heuristic baseline for comparisons.
- Implement an initial RL agent.
- Start with tabular Q-learning for a sufficiently small discretized state, or use DQN for a richer state representation.
- Train and test on synthetic or replayable workloads.
- Expose a stable inference interface.
- Evaluate the learned policy against baseline strategies.

Deliverables:

- RL environment and agent.
- Training and evaluation scripts.
- State/action/reward documentation.
- Model checkpoint or policy configuration.
- Baseline comparison results.

**Acceptance criteria:** Given a valid state and candidate set, the policy returns a valid action and can be evaluated reproducibly.

### Member 4 — Linux Prefetch Executor

**Module:** `src/prefetch/`

Responsibilities:

- Investigate `readahead()` and `posix_fadvise()` with `POSIX_FADV_WILLNEED`.
- Implement a controlled file-backed prefetching interface.
- Accept an explicitly registered file and a byte offset and length.
- Validate offsets and lengths against file boundaries.
- Add configurable request-size limits and duplicate suppression.
- Implement dry-run mode.
- Log every request, its execution status and relevant resource metrics.
- Document the limitations of file-level prefetching and physical block tracing.

Deliverables:

- Working Linux prefetch executor.
- Example using a dedicated test file.
- Structured execution logs.
- Safety and configuration documentation.
- Enabled-versus-disabled prototype benchmark.

**Acceptance criteria:** The executor safely issues file-backed prefetch requests within configured limits and records what it attempted.

Note: Prefetch APIs are advisory and may not guarantee that the requested data is resident when the call returns. Their exact behavior depends on the filesystem, kernel, storage stack and cache state.

### Member 5 — Benchmarking and Evaluation

**Module:** `evaluation/` in the current checkout (the proposed architecture names this `src/evaluation/`)

Responsibilities:

- Design repeatable sequential, random, repeated and mixed-access workloads.
- Develop fio-based and custom benchmark scripts.
- Define performance metrics and measurement methods.
- Compare no additional prefetching, heuristic prefetching and RL prefetching.
- Record latency, throughput, extra I/O, prefetch usefulness and resource consumption.
- Control workload parameters and cache conditions.
- Produce plots and a reproducible evaluation report.
- Coordinate end-to-end integration and experimental validation.

Deliverables:

- Benchmark scripts.
- Structured result files.
- Metric definitions.
- Performance plots.
- Experiment report.

**Acceptance criteria:** Another team member can reproduce the benchmark and compare the strategies using the same workload and measurement protocol.

---

## 4. Shared Interfaces and Data Contracts

Interfaces must be agreed upon before implementation diverges.

### 4.1 Normalized I/O Event

The following JSON object is an illustrative schema, not a claim that every tracing source supplies all fields.

```json
{
  "timestamp_ns": 1234567890,
  "pid": 1234,
  "operation": "READ",
  "device": "nvme0n1",
  "block_address": 1048576,
  "size_bytes": 4096,
  "latency_us": 250,
  "file_id": null,
  "file_offset": null,
  "source": "linux_tracepoint"
}
```

Field definitions:

| Field | Meaning |
|---|---|
| `timestamp_ns` | Event timestamp in nanoseconds |
| `pid` | Process identifier, if available |
| `operation` | Read, write or another supported operation |
| `device` | Storage device identifier |
| `block_address` | Device-level block address when available |
| `size_bytes` | Request size in bytes |
| `latency_us` | Observed latency when a valid completion measurement is available |
| `file_id` | Registered file identifier, if correlated |
| `file_offset` | File-relative byte offset, if correlated |
| `source` | Instrumentation source |

Unknown or unavailable values must be represented as null rather than fabricated.

### 4.2 Candidate Prefetch Range

Member 2 should expose candidate ranges in a normalized form.

```json
{
  "file_id": "file_001",
  "offset_bytes": 1048576,
  "length_bytes": 16384,
  "confidence": 0.8,
  "reason": "sequential_pattern"
}
```

`confidence` is optional and must have a defined interpretation if used.

Only registered, accessible files are valid targets for the initial executor.

### 4.3 RL State

A preliminary state may contain:

```json
{
  "sequentiality": 0.8,
  "recent_read_frequency": 12,
  "mean_interarrival_ms": 4.5,
  "estimated_working_set_bytes": 1048576,
  "outstanding_prefetch_bytes": 16384,
  "candidate_count": 4
}
```

These example values are illustrative. Member 2 and Member 3 must finalize the feature definitions, units, normalization and missing-value handling together.

The state should contain only information available at decision time. Future accesses must not leak into the observation.

### 4.4 RL Action

The initial action space should remain small.

For example:

```json
{
  "mode": "PREFETCH",
  "candidate_index": 0,
  "length_bytes": 16384
}
```

Supported actions should include:

- `NO_PREFETCH`
- `PREFETCH` a valid candidate range, with a permitted length

The executor must validate the action independently. The RL agent must never be trusted to supply unrestricted paths, offsets or lengths.

### 4.5 Prefetch Execution Result

```json
{
  "request_id": "prefetch_0001",
  "file_id": "file_001",
  "offset_bytes": 1048576,
  "length_bytes": 16384,
  "status": "SUBMITTED",
  "execution_duration_us": 120,
  "timestamp_ns": 1234567990
}
```

Possible statuses include `DRY_RUN`, `SUBMITTED`, `REJECTED` and `ERROR`.

A submitted request does not prove that the data was read from storage or that it helped a later demand read.

### 4.6 Integration Contracts

| Connection | Contract owner | Required agreement |
|---|---|---|
| Collector → Features | Members 1 and 2 | Event fields, timestamp units, missing values |
| Features → RL | Members 2 and 3 | State schema, candidate format, feature order |
| RL → Executor | Members 3 and 4 | Action schema, allowed ranges, limits |
| Executor → Evaluation | Members 4 and 5 | Execution logs, request IDs, status fields |
| Evaluation → RL | Members 3 and 5 | Reward, outcome association, feedback timing |

All contracts should be documented in `docs/` and version-controlled.

---

## 5. Reinforcement Learning Design

### 5.1 State

The state should describe the workload and current prefetching conditions.

Possible features:

- Recent sequential access ratio.
- Read frequency and recency.
- Reuse distance or an estimate of repeated access.
- Inter-arrival time.
- Candidate prefetch ranges.
- Outstanding prefetch bytes.
- Recent useful and wasted prefetch volume.
- Recent demand-read latency estimates.
- Resource pressure, when reliably observable.

Start with a small state space. Add complexity only when the baseline implementation works.

### 5.2 Action Space

The agent initially chooses between doing nothing and prefetching a candidate range.

A small discrete action space can vary the prefetch length, for example:

- No prefetch.
- Prefetch 4 KiB.
- Prefetch 16 KiB.
- Prefetch 64 KiB.

The permitted sizes are initial experimental parameters, not universal optimal values. They must be configurable and constrained by file boundaries and system limits.

The action space can later be expanded to include candidate selection and prefetch distance.

### 5.3 Reward Function

A conceptual reward function is:

\[
R_t =
\alpha B_{\text{useful}}
-\beta B_{\text{wasted}}
-\gamma L_{\text{demand}}
-\delta C_{\text{resource}}
\]

Where:

- \(B_{\text{useful}}\): prefetched bytes subsequently consumed before eviction or invalidation.
- \(B_{\text{wasted}}\): prefetched bytes not consumed within a defined evaluation window.
- \(L_{\text{demand}}\): measured demand-read latency or a properly defined latency penalty.
- \(C_{\text{resource}}\): additional I/O, memory pressure or other resource cost.
- \(\alpha,\beta,\gamma,\delta\): configurable weights.

The team must normalize units or scale these quantities before combining them.

Important design requirements:

1. Avoid rewarding the agent merely for issuing many prefetch requests.
2. Do not count a cache hit as a benefit unless its measurement is trustworthy.
3. Avoid double-counting bytes or requests.
4. Define a fixed or workload-appropriate window for deciding whether a prefetch was useful.
5. Include a penalty for prefetching data that is never consumed.
6. Account for the fact that an action may affect future performance rather than only the next event.

The initial implementation may use a delayed reward when the usefulness of a prefetch becomes known.

### 5.4 Training Strategy

Recommended progression:

1. Validate the environment with a no-prefetch policy.
2. Implement a sequential heuristic baseline.
3. Implement a small RL agent.
4. Train using synthetic workloads.
5. Test using replayable traces.
6. Run online inference in dry-run mode.
7. Enable real prefetching under controlled conditions.
8. Evaluate performance using repeated experiments.

Do not assume that a policy trained on synthetic workloads will generalize to arbitrary applications.

---

## 6. Real-Time Linux Data Collection

The collector should initially observe I/O without changing system behavior.

Possible instrumentation sources include:

- Linux block-I/O tracepoints.
- eBPF/BCC.
- bpftrace.
- Existing Linux I/O tracing tools for validation.

The choice depends on kernel version, privileges, available tooling and the level of detail required.

### File Identity and Block Mapping

The system needs to distinguish two related but different observations:

1. File-level operations: application reads against a file and file-relative offsets.
2. Block-level operations: requests that reach the block layer and the corresponding device activity.

These are not one-to-one. Page-cache hits may generate no physical disk request; requests may be merged or split; and filesystem metadata or background I/O may appear in block traces.

Therefore, the first version should use one of the following approaches:

- Instrument controlled workloads with known file operations and offsets.
- Add suitable file-level instrumentation alongside block-level tracing.
- Maintain explicit file registrations and correlate observations where the available data supports it.

Do not assume that a block address can always be mapped directly back to a filename.

### Safety Requirements

- Start in observation-only mode.
- Avoid tracing sensitive application data unnecessarily.
- Do not collect file contents.
- Document required privileges.
- Avoid uncontrolled high-volume tracing.
- Measure collector overhead.
- Use a dedicated test workload and storage location.

---

## 7. Linux Prefetching Strategy

The initial executor should work with registered files.

Potential interfaces:

- `readahead()` for requesting file data to be read ahead.
- `posix_fadvise()` with `POSIX_FADV_WILLNEED` for advising the kernel about anticipated use.

The implementation should be tested against the target Linux kernel and filesystem.

### Initial Execution Flow

1. Receive a validated action from the RL module.
2. Resolve the registered file identifier.
3. Validate the file handle, offset and length.
4. Enforce per-request and outstanding-work limits.
5. Submit the prefetch request.
6. Record the result and execution duration.
7. Observe subsequent access and resource usage.
8. Send outcome information to the evaluation module.

### Limits and Failure Handling

- Maximum bytes per request.
- Maximum outstanding prefetch bytes.
- Maximum prefetch rate.
- Duplicate request suppression.
- File boundary checks.
- Invalid or stale file-handle handling.
- Permission errors and unsupported filesystem behavior.
- Dry-run mode.
- Explicit shutdown and cleanup.

The initial prototype must not write directly to a raw block device or attempt to inject arbitrary physical blocks into the kernel page cache.

---

## 8. Repository Structure

Use the following initial structure and adjust it only when necessary.

```text
rl-disk-prefetch/
├── README.md
├── pyproject.toml
├── requirements.txt
├── .gitignore
├── config/
│   ├── default.yaml
│   └── benchmark.yaml
├── docs/
│   ├── architecture.md
│   ├── event-schema.md
│   ├── rl-design.md
│   ├── safety.md
│   └── benchmark-methodology.md
├── src/
│   ├── collector/
│   │   ├── __init__.py
│   │   └── collector.py
│   ├── features/
│   │   ├── __init__.py
│   │   └── extractor.py
│   ├── rl/
│   │   ├── __init__.py
│   │   ├── environment.py
│   │   ├── agent.py
│   │   └── train.py
│   ├── prefetch/
│   │   ├── __init__.py
│   │   └── executor.py
│   ├── evaluation/
│   │   ├── __init__.py
│   │   ├── metrics.py
│   │   └── run_benchmarks.py
│   └── common/
│       ├── __init__.py
│       ├── schemas.py
│       └── config.py
├── tests/
│   ├── test_schemas.py
│   ├── test_features.py
│   ├── test_rl.py
│   ├── test_prefetch.py
│   └── test_integration.py
├── workloads/
│   ├── generate_sequential.py
│   ├── generate_random.py
│   └── generate_repeated.py
├── scripts/
│   ├── setup_linux.sh
│   └── run_demo.sh
├── models/
│   └── .gitkeep
├── data/
│   └── .gitkeep
└── results/
    └── .gitkeep
```

Do not commit large trace files, model checkpoints, generated benchmark data or sensitive logs unless explicitly required. Use `.gitignore` and document how to reproduce them.

### Current repository integration

The checked-out repository currently uses top-level `collector/`, `processor/`,
`tests/` and `workloads/` directories rather than the proposed `src/` layout
shown above. Task 5 is therefore integrated as a top-level `evaluation/` package
that consumes the existing collector JSONL schema and reuses
`processor/metrics.py`. See [`docs/evaluation.md`](docs/evaluation.md) for the manifest
format, run instructions, and measurement caveats. The architecture can be
reorganized later as a coordinated team change; do not move shared modules just
for Task 5.

Person 2's feature engineering module is also implemented in the current
checkout as a top-level `features/` package. It consumes the collector event
schema, maintains per-file/per-device rolling histories, calculates workload
features, emits ranked file-backed prefetch candidates when reliable file
correlation is present, and provides a versioned RL state representation.
Block-only predictions are diagnostic and are not sent to the file-backed
executor. See [`docs/features.md`](docs/features.md) and
[`docs/interfaces.md`](docs/interfaces.md) for feature definitions and the
proposed module handoff.

---

## 9. Development Setup

### Operating System

Use a supported Linux distribution with a reasonably recent kernel. Ubuntu is a practical starting point, but the exact version should be selected after validating the tracing dependencies.

### Basic Environment

```bash
git clone <repository-url>
cd rl-disk-prefetch

python3 -m venv .venv
source .venv/bin/activate

python -m pip install --upgrade pip
pip install -r requirements.txt
```

Replace `<repository-url>` with the actual repository URL.

The requirements file should be maintained by the team. Include only dependencies actually needed by the chosen implementation.

### Linux Tools

Potential dependencies include:

- Python 3.
- fio.
- eBPF/BCC or bpftrace, depending on the chosen collector.
- Linux tracing utilities for validation.
- PyTorch if the RL implementation uses it.
- NumPy and Matplotlib.
- pytest for testing.

Installation commands vary by distribution and kernel. Member 1 should document the verified commands rather than assuming a single setup works everywhere.

### Permissions

Some tracing facilities require elevated privileges or specific capabilities. Use the minimum permissions necessary and document any privileged command.

Do not run the full Python application as root by default merely because the collector needs elevated permissions. Separate the privileged collector from unprivileged feature processing, policy inference and reporting where practical.

---

## 10. Testing Strategy

### Unit Tests

Each module must be testable independently.

**Collector**

- Validate event fields and types.
- Test missing optional fields.
- Check timestamp ordering and shutdown behavior.
- Confirm events are captured during a known workload.

**Feature Engineering**

- Test sequential access detection.
- Test random access handling.
- Test repeated access patterns.
- Test empty histories and missing fields.
- Verify that feature values are deterministic for identical traces.

**RL Agent**

- Test valid state inputs.
- Test action validity.
- Test reward calculation.
- Verify reproducible evaluation with fixed seeds where applicable.
- Compare against a baseline.

**Prefetch Executor**

- Test valid and invalid ranges.
- Test file boundary checks.
- Test dry-run behavior.
- Test error handling and configured limits.
- Ensure tests cannot accidentally target arbitrary system files or devices.

**Evaluation**

- Test metric calculations using known synthetic examples.
- Validate CSV/JSON output.
- Verify that experiment configurations are recorded.
- Ensure missing measurements are not treated as zero.

### Integration Tests

The minimum end-to-end test should:

1. Generate or replay an I/O trace.
2. Process events into features.
3. Generate a valid RL action.
4. Send the action to a mocked executor or dry-run executor.
5. Record the outcome.
6. Compute a reward.
7. Produce a structured experiment result.

After this succeeds, run a controlled Linux experiment using the actual collector and executor.

---

## 11. Benchmarking Methodology

The evaluation must establish whether the system is useful, not merely whether the agent can issue prefetch requests.

### Workload Types

| Workload | Purpose |
|---|---|
| Sequential reads | Test whether the system can anticipate predictable forward reads |
| Random reads | Test behavior under low predictability |
| Repeated reads | Test whether repeated access patterns can be learned |
| Mixed workload | Test adaptation when access behavior changes |
| Changing workload | Test how quickly the policy responds to shifts in access patterns |

Use controlled test files with known sizes and access patterns. Start with a workload that fits the available storage capacity and does not endanger important data.

### Baselines

Compare at least these three configurations:

1. **No additional prefetching:** Application and OS behavior without the project's additional prefetch requests.
2. **Heuristic prefetching:** A fixed sequential or pattern-based prefetch policy.
3. **RL prefetching:** The learned policy with the same execution and resource limits.

Where useful, include the platform's normal read-ahead behavior as part of the baseline rather than incorrectly treating the OS as having no prefetching.

### Metrics

**Performance**

- Demand-read latency: median, p95 and p99 where enough samples exist.
- Throughput in bytes per second.
- Total workload completion time.

**Prefetch effectiveness**

- Useful prefetched bytes.
- Wasted prefetched bytes.
- Useful prefetch ratio.
- Additional bytes read due to prefetching.
- Duplicate or redundant prefetch requests.

Define the useful prefetch ratio as:

\[
\text{Useful ratio} =
\frac{\text{Prefetched bytes consumed within the evaluation window}}
{\text{Total prefetched bytes}}
\]

Specify how overlapping requests, evictions, partial consumption and repeated reads are handled.

**Resource cost**

- CPU utilization.
- Memory use where measurable.
- Additional I/O volume.
- Outstanding prefetch work.
- Collector and agent overhead.

### Measurement Caveats

- A successful prefetch API call does not prove the data came from storage.
- Data may already be in the page cache.
- Block-level events cannot directly measure all cache hits.
- Cache state can differ between benchmark repetitions.
- Storage devices and filesystems may perform their own read-ahead.
- Request merging can make logical prefetch requests differ from observed device I/O.

Use controlled file-level instrumentation and block-level observations together where possible. If exact cache-hit measurement is unavailable, label the metric as a proxy and document its limitations.

### Experimental Procedure

For each workload:

1. Record the system configuration and workload parameters.
2. Record file size, access pattern and benchmark duration.
3. Establish the cache-state protocol.
4. Run each strategy under the same conditions.
5. Repeat each experiment several times.
6. Store raw results in CSV or JSON.
7. Calculate summary statistics.
8. Compare RL with the baselines.
9. Report regressions as well as improvements.

Do not claim that the RL policy is superior unless the measured results support that conclusion.

---

## 12. Project Milestones

### Week 1 — Independent Prototypes

- Member 1: Real-time collector prototype.
- Member 2: Feature extraction and synthetic traces.
- Member 3: RL environment and initial policy.
- Member 4: File-prefetch prototype.
- Member 5: Benchmark workloads and metrics.

**Milestone:** Every member demonstrates a working component without depending on the others.

### Week 2 — Module Validation

- Validate each module with repeatable tests.
- Finalize schemas and interfaces.
- Train and evaluate an initial RL policy.
- Test the executor under controlled conditions.
- Run the first baseline experiments.

**Milestone:** All modules satisfy their acceptance criteria.

### Week 3 — Integration

- Connect the collector to the feature pipeline.
- Connect features to the RL policy.
- Connect the policy to the executor.
- Record execution outcomes and compute rewards.
- Run the end-to-end pipeline in dry-run mode before enabling actual prefetching.

**Milestone:** A complete controlled workflow runs from observed events to decisions and measured outcomes.

### Week 4 — Evaluation and Demonstration

- Run real Linux workloads.
- Compare RL against baseline policies.
- Measure performance and resource overhead.
- Fix correctness and integration issues.
- Produce plots, documentation and a reproducible demonstration.

**Milestone:** A working prototype and an evidence-based evaluation report.

---

## 13. Git Workflow

Each member should work on a separate branch.

Suggested branches:

- `feature/io-collector`
- `feature/feature-engineering`
- `feature/rl-agent`
- `feature/prefetch-executor`
- `feature/benchmarking`

Recommended workflow:

```bash
git checkout -b feature/your-module

# Implement and test your module

git add .
git commit -m "Implement initial module"
git push -u origin feature/your-module
```

Submit a pull request for review before merging into the main branch.

Rules:

1. Do not change shared schemas without informing affected members.
2. Keep commits small and focused.
3. Include tests with each implementation.
4. Document environment-specific dependencies.
5. Avoid committing generated datasets and model files unnecessarily.
6. Keep `main` in a runnable state.

---

## 14. Risks and Mitigations

| Risk | Mitigation |
|---|---|
| Kernel tracing setup differs across systems | Select and validate one Linux environment early |
| File identity cannot be inferred from block events | Add file-level instrumentation or use controlled workloads |
| RL fails to outperform heuristics | Keep baselines and treat a negative result as a valid experimental finding |
| Prefetching increases I/O without reducing latency | Enforce budgets and measure wasted reads |
| Page-cache state distorts results | Define and repeat a controlled cache-state protocol |
| Reward arrives later than the action | Associate requests with outcomes using stable request IDs and a defined evaluation window |
| Integration delays | Freeze schemas early and use mocks |
| Excessive system privileges | Separate privileged tracing from unprivileged components |
| Prefetch requests are advisory | Record actual outcomes instead of assuming successful completion |
| Online learning destabilizes behavior | Start with offline training and dry-run evaluation |

---

## 15. Definition of Done

The first version is complete when all of the following are satisfied:

- [ ] The collector captures real Linux I/O events.
- [ ] Events are converted into documented workload features.
- [ ] The RL agent produces valid prefetch decisions.
- [ ] The executor issues controlled file-backed prefetch requests.
- [ ] The system records outcomes and computes a documented reward.
- [ ] The evaluation framework compares the RL policy with appropriate baselines.
- [ ] Tests cover the individual modules and the integrated pipeline.
- [ ] Experiments report latency, throughput, useful prefetching, wasted I/O and resource overhead where measurable.
- [ ] The project can be installed and run using documented instructions.
- [ ] The results are reproducible and limitations are clearly stated.

## 16. Immediate Action Items

All members should begin in parallel.

1. **Member 1:** Select the Linux tracing approach and produce a sample event log.
2. **Member 2:** Implement the normalized event schema, feature extractor and candidate generator using synthetic events.
3. **Member 3:** Define the initial RL state, action space and reward, then build a replayable agent.
4. **Member 4:** Implement file-level prefetching against a dedicated test file, including dry-run mode.
5. **Member 5:** Build repeatable workloads and a baseline benchmark that emits structured results.

On Day 1, Members 1 and 2 must agree on the event schema. Members 2 and 3 must agree on the state and candidate format. Members 3 and 4 must agree on the action format.

By the end of Week 1, every member should be able to demonstrate their module independently.

---

## 17. Final Project Goal

The goal is not simply to train an RL model or demonstrate that Linux can prefetch a file.

The goal is to build a measurable, modular system that learns when prefetching is beneficial, executes its decisions safely, and demonstrates through controlled experiments whether the learned policy improves upon simpler alternatives.

**Primary success criterion:** A reproducible Linux prototype that connects real I/O observations to RL-driven prefetch decisions and evaluates their actual performance impact.

Performance improvement is an experimental objective, not a guaranteed outcome.