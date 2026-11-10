"""Run matched cold-cache online comparisons without manual repetition."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from integration.online_experiment import run_online_experiment


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("file", type=Path)
    parser.add_argument("--pattern", choices=("sequential", "random", "repeated"), default="sequential")
    parser.add_argument("--repetitions", type=int, default=3)
    parser.add_argument("--output-dir", type=Path, default=Path("results/online-comparison"))
    parser.add_argument("--live", action="store_true")
    parser.add_argument("--seed", type=int, default=0)
    parser.add_argument("--budget-bytes", type=int, default=32 * 1024 * 1024)
    parser.add_argument("--prefetch-every", type=int, default=16)
    parser.add_argument("--prefetch-chunk-bytes", type=int, default=65536)
    args = parser.parse_args()
    if args.repetitions <= 0:
        parser.error("--repetitions must be positive")

    args.output_dir.mkdir(parents=True, exist_ok=True)
    rows = []
    for repetition in range(1, args.repetitions + 1):
        for policy in ("no_prefetch", "adaptive"):
            stem = f"{args.pattern}-{policy}-{repetition}"
            rows.append(run_online_experiment(
                args.file,
                pattern=args.pattern,
                policy=policy,
                output_path=args.output_dir / f"{stem}.jsonl",
                prefetch_log_path=args.output_dir / f"{stem}-prefetch.jsonl",
                seed=args.seed,
                dry_run=not args.live,
                cold_cache=True,
                budget_bytes=args.budget_bytes,
                prefetch_every=args.prefetch_every,
                prefetch_chunk_bytes=args.prefetch_chunk_bytes,
            ) | {"repetition": repetition})
    report = args.output_dir / "summary.json"
    report.write_text(json.dumps(rows, indent=2, sort_keys=True), encoding="utf-8")
    print(json.dumps({"runs": len(rows), "summary": str(report)}, sort_keys=True))


if __name__ == "__main__":
    main()
