# RL policy module

The `rl` package consumes feature snapshots from `features.FeatureExtractor`.
Action `0` means `NO_PREFETCH`; actions `1..N` select the corresponding
ranked candidate. `rl.policy.decision_to_action` converts a selected candidate
to the existing `prefetch.PrefetchAction` without bypassing executor validation.

`QLearningAgent` is a deterministic tabular agent when given a fixed seed.
`NoPrefetchPolicy` and `SequentialPolicy` provide comparison baselines.
`AdaptiveSequentialPolicy` adds a warm-up baseline, confidence gate, request
throttling, and latency-based backoff.
Rewards are calculated from executor outcomes with `calculate_reward`; a
successful advisory syscall is not considered useful unless outcome
instrumentation supplies `useful_bytes`.

## End-to-end replay

Run the complete dry-run path with:

```bash
python -m integration.pipeline trace.jsonl \
  --policy rl \
  --decision-log results/decisions.jsonl \
  --prefetch-log results/prefetch.jsonl
```

For file-backed candidates, register approved files explicitly:

```bash
python -m integration.pipeline trace.jsonl --policy heuristic \
  --file dataset=/data/test.bin --prefetch-log results/prefetch.jsonl
```

The default is dry-run. Use `--live` only on a controlled Linux workload.

## Training and checkpoints

Train from replay transitions containing `snapshot`, `action`, `reward`, and
optionally `next_snapshot`:

```bash
python -m rl.train transitions.jsonl --checkpoint models/policy.json --episodes 10
python -m integration.pipeline trace.jsonl --policy rl \
  --model models/policy.json --prefetch-log results/prefetch.jsonl
```

Checkpoints are JSON and contain the versioned Q-table and hyperparameters.
Rewards should come from executor outcome instrumentation, not merely from a
successful advisory syscall.

Online records now include the full feature snapshot. Convert measured online
records into training transitions:

```bash
python -m rl.build_transitions \
  results/adaptive-comparison/sequential-adaptive-1.jsonl \
  data/sequential-transitions.jsonl
python -m rl.train data/sequential-transitions.jsonl \
  --checkpoint models/policy.json --episodes 5 --seed 7
```

The current transition reward is measured demand latency (with rejection/error
penalties). This is a valid latency objective, but it does not claim
prefetch-usefulness bytes unless outcome instrumentation provides them.

## Online experiment

To ensure prefetch decisions happen before demand reads, run the workload
through the online harness:

```bash
python -m integration.online_experiment "$HOME/io_test.bin" \
  --pattern sequential --policy heuristic --live \
  --output results/online-sequential.jsonl \
  --prefetch-log results/online-sequential-prefetch.jsonl
```

Run the same command with `--policy no_prefetch` for the baseline. The harness
records demand-read latency and executor status on one timeline. Kernel
`posix_fadvise` remains advisory, so usefulness must still be measured with
additional cache/outcome instrumentation.

For matched measurements, run the comparison harness instead of manually
repeating commands:

```bash
python -m integration.compare_online "$HOME/io_test.bin" \
  --pattern sequential --repetitions 3 --live \
  --output-dir results/online-comparison
cat results/online-comparison/summary.json
```

Each run requests eviction of the test file's cache pages, uses the same
deterministic access order for both policies, and records wall-clock time,
demand-read latency, cache-reset capability, and executor budget. Treat the
results as comparable only when `cache_reset_supported` is true on Linux.
