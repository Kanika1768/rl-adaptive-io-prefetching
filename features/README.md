# Features package

See [`docs/features.md`](../docs/features.md) for the complete feature and
state schema. Public entry points are exported from `features`:

- `FeatureExtractor` / `FeatureSnapshot`
- `normalize_event`
- `features.synthetic.generate_synthetic_trace`
- `replay_jsonl`

Run `python -m features.replay --help` for trace replay options.
