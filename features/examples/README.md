# Synthetic feature traces

These JSONL traces are deterministic examples for Person 2's feature extractor.
They use the project's normalized `block_rq_issue` event shape and include
synthetic file identity/offset fields so file-backed candidate generation can
be tested without claiming that a block tracepoint normally provides those
fields. Use `file_id=null` / `file_offset=null` to test block-only mode.

Regenerate the traces from the repository root with:

```bash
python -m features.synthetic --workload sequential --events 32 --seed 7 --output features/examples/sequential_trace.jsonl
python -m features.synthetic --workload random --events 32 --seed 7 --output features/examples/random_trace.jsonl
python -m features.synthetic --workload repeated --events 32 --seed 7 --output features/examples/repeated_trace.jsonl
python -m features.synthetic --workload mixed --events 32 --seed 7 --output features/examples/mixed_trace.jsonl
```

These are synthetic fixtures for deterministic tests, not measurements from a
real Linux storage device.
