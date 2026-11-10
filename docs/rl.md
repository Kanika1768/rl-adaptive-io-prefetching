# RL policy module

The `rl` package consumes feature snapshots from `features.FeatureExtractor`.
Action `0` means `NO_PREFETCH`; actions `1..N` select the corresponding
ranked candidate. `rl.policy.decision_to_action` converts a selected candidate
to the existing `prefetch.PrefetchAction` without bypassing executor validation.

`QLearningAgent` is a deterministic tabular agent when given a fixed seed.
`NoPrefetchPolicy` and `SequentialPolicy` provide comparison baselines.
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
