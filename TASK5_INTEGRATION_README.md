# Task 5 integration patch — install instructions

This patch is designed to be extracted **into the root of your existing project**
(the same directory that contains `collector/`, `processor/`, `tests/`,
`workloads/` and `readme.md`). It does not contain another copy of the whole
repository or a `.git` directory.

## Before extracting

1. In GitHub Desktop, select `main` in the branch picker.
2. Use **Branch → New Branch…** and create `feature/task-5-evaluation` from
   `main`. If you have uncommitted changes, preserve/commit them first.
3. Keep the source repository folder open; do not make a nested project folder.

## Extract the ZIP

Extract the ZIP contents directly into the existing project root. Windows may
ask whether to replace `processor/metrics.py` and `readme.md`; replace those two
files because the patch extends them for integration. It adds `evaluation/`,
`docs/evaluation.md`, and `tests/test_evaluation.py`. All other existing files
are left in place.

## Validate the integration

From the project root in the VS Code terminal:

```bash
python -m pytest -q
```

The complete current test suite should pass. Then run the synthetic smoke test:

```bash
python -m evaluation.benchmark evaluation/examples/benchmark_manifest.csv --out-dir results/evaluation-smoke
```

Review `results/evaluation-smoke/summary_results.csv` and
`results/evaluation-smoke/benchmark_report.json`.

**Important:** Files under `evaluation/examples/traces/` are fabricated smoke-test
fixtures used to verify the wiring. They are not real Linux measurements and
must not be used as project performance results. For your report, create a
manifest referencing measured traces from controlled runs of `no_prefetch`,
`heuristic` and `rl`. See `docs/evaluation.md`.

This patch reuses the existing collector JSONL schema and `processor/metrics.py`.
It does not pretend that the RL agent or executor is already integrated. Where
those modules are not yet connected, the report labels the missing measurements
as unavailable instead of fabricating prefetch usefulness or cache-hit data.
