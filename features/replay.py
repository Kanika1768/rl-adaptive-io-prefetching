"""Command-line replay of collector JSONL traces through feature extraction."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from .extractor import FeatureExtractor


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Replay a collector JSONL trace and emit feature snapshots."
    )
    parser.add_argument("trace", help="Input normalized collector JSONL trace")
    parser.add_argument(
        "--output", default="results/features/replay.jsonl",
        help="Output feature-snapshot JSONL path",
    )
    parser.add_argument("--window-seconds", type=float, default=10.0)
    parser.add_argument("--max-history", type=int, default=256)
    parser.add_argument("--max-candidates", type=int, default=4)
    args = parser.parse_args()

    extractor = FeatureExtractor(
        history_window_seconds=args.window_seconds,
        max_history=args.max_history,
        max_candidates=args.max_candidates,
    )
    snapshots = extractor.replay_jsonl(args.trace, output_path=args.output)
    summary = {
        "input_trace": str(Path(args.trace)),
        "snapshots_written": len(snapshots),
        "file_candidate_snapshots": sum(bool(item.candidates) for item in snapshots),
        "block_prediction_snapshots": sum(bool(item.block_predictions) for item in snapshots),
        "output": args.output,
    }
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
