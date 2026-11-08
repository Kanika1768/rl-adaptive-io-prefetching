# Task 5 — Benchmarking and Evaluation

This evaluator is integrated into the repository's current layout. It uses the
JSONL records produced by `collector/tracefs_collector.py` and the metrics
implementation in `processor/metrics.py`; it does not create a separate
simulator or assume that the RL agent/executor already exists.

## Current integration boundary

The current collector produces block-layer events (`block_bio_queue`,
`block_rq_issue`, `block_rq_complete`). The evaluator can measure observed
request volume, byte volume, IOPS, throughput and issue-to-completion latency
for events that can be paired by device and starting sector.

Block-layer traces alone do **not** identify all page-cache hits, prove that a
prefetch was useful, or necessarily distinguish an application's demand I/O
from prefetch-related I/O. Use the file-level instrumentation and the
executor's request/outcome logs when those components are ready. The evaluator
records submitted prefetches separately from useful/wasted bytes; it never
counts a submitted request as useful automatically.

## Manifest format

Create a CSV manifest with one row for each captured run:

```csv
workload,strategy,trial,trace_path,duration_seconds,prefetch_log_path
sequential,no_prefetch,1,../data/no_prefetch.jsonl,30,
sequential,heuristic,1,../data/heuristic.jsonl,30,../data/heuristic_prefetch.jsonl
sequential,rl,1,../data/rl.jsonl,30,../data/rl_prefetch.jsonl
```

- `workload`: workload name, for example `sequential`, `random`, `repeated`,
  `mixed` or `changing`.
- `strategy`: exactly `no_prefetch`, `heuristic` or `rl`.
- `trial`: unique label within each workload/strategy pair.
- `trace_path`: collector output JSONL path. Relative paths are resolved from
  the manifest's directory.
- `duration_seconds`: measured end-to-end workload duration; recommended. If
  blank, the evaluator falls back to the trace timestamp span and marks it as
  an estimate.
- `prefetch_log_path`: optional JSONL from the executor. Expected fields include
  `status`, `length_bytes`, and, when available from outcome instrumentation,
  `useful_bytes` and `wasted_bytes`.

A sample manifest and synthetic trace fixtures are in
`evaluation/examples/`. They are only smoke-test data and must not be reported
as actual Linux performance results.

## Run the evaluator

From the repository root, after adding each measured trace to your manifest:

```bash
python -m evaluation.benchmark evaluation/your_manifest.csv --out-dir results/evaluation
```

It writes:

- `results/evaluation/per_run_results.csv` — metrics for every run.
- `results/evaluation/summary_results.csv` — mean and standard deviation by
  workload and strategy, with comparisons to the no-prefetch baseline where
  that baseline is present.
- `results/evaluation/benchmark_report.json` — machine-readable full report,
  including warnings and limitations.
- `results/evaluation/latency_comparison.png` and
  `results/evaluation/throughput_comparison.png` — charts when Matplotlib is
  installed and the relevant metrics are available.

You can also calculate metrics from one trace without running a full
comparison:

```bash
python -m processor.metrics path/to/trace.jsonl --duration 30 --output results/one_run.json
```

## Measurement protocol

1. Run the same workload definition for all three strategies.
2. Use the same test file, block size, run duration, executor budget and machine
   configuration.
3. Decide and document cache-state handling. Do not assume that `DONTNEED` or
   a successful prefetch call proves that the cache is empty/full.
4. Perform multiple trials per workload and strategy; keep the raw trace and
   prefetch log for each trial.
5. Record measured wall-clock duration in the manifest.
6. Compare medians/p95/p99 demand-read latency only when enough correctly paired
   samples exist. Interpret these block-layer latency values as observed request
   latency, not end-to-end application latency.
7. Report regressions and limitations as well as improvements. Do not claim the
   RL policy is better unless the controlled measurements support that claim.

## Prefetch log contract

A log line should be a JSON object with at least `request_id`, `status`,
`offset_bytes`, and `length_bytes`, plus the executor's relevant timestamp and
file identifier when available. Use statuses consistently with the shared
contract (`DRY_RUN`, `SUBMITTED`, `REJECTED`, `ERROR`). An outcome-aware layer may
add `useful_bytes` and `wasted_bytes` after associating a request with later
consumption/eviction events. The evaluator will only report those latter
metrics when the supplied log explicitly contains them for every entry.

Do not modify the shared event, action or executor-result schema without
coordinating with the owning team members.
