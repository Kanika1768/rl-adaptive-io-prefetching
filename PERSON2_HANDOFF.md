# Person 2 implementation handoff

This patch adds the feature-engineering and workload-modeling workstream in
`taskdistribution.md`.

## Added

- `features/`: normalized event handling, rolling access history, workload
  feature extraction, deterministic candidate prediction, synthetic workloads
  and JSONL trace replay.
- `tests/test_features.py`: deterministic tests for sequential, random,
  repeated and mixed traces, normalization, missing fields, candidate
  contracts, file boundaries and replay.
- `docs/features.md`: feature definitions, units, state vector and prediction
  semantics.
- `docs/interfaces.md`: proposed version-1 contracts between modules.

## Run from the repository root

```powershell
python -m pytest -q tests/test_features.py
python -m features.synthetic --workload mixed --events 64 --seed 7 --output features/examples/mixed_trace.jsonl
python -m features.replay features/examples/mixed_trace.jsonl --output results/features/mixed.jsonl
```

The complete project test suite was also run against the uploaded project
snapshot: `121 passed`.

## Integration caveat

The checked-in collector normally provides block-layer addresses while
`file_id` and `file_offset` can be null. The feature extractor can still
calculate device-level workload features and diagnostic block predictions in
that situation, but it will not fabricate file-backed executor candidates.
A file candidate is emitted only when reliable file identity and file-relative
offset are available. The executor must always validate every candidate
independently.

The state and candidate contracts in `docs/interfaces.md` are a version-1
proposal for review with Person 3 and Person 4, not a claim that the team has
already frozen all interfaces.
