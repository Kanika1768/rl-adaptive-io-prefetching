"""Connect collector traces, features, policies, and the safe executor."""

from __future__ import annotations

import argparse
import json
from contextlib import nullcontext
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping

from features import FeatureExtractor
from prefetch import FileRegistry, SafePrefetchExecutor
from rl import NoPrefetchPolicy, QLearningAgent, SequentialPolicy, decision_to_action


@dataclass(frozen=True)
class PipelineResult:
    """Summary of one replayed trace."""

    snapshot_count: int
    decision_count: int
    executor_count: int
    selected_count: int
    rejected_count: int
    policy: str
    decision_log_path: Path | None
    prefetch_log_path: Path | None


def _read_events(trace_path: Path) -> list[dict[str, Any]]:
    events: list[dict[str, Any]] = []
    with trace_path.open("r", encoding="utf-8") as stream:
        for line_number, line in enumerate(stream, start=1):
            if not line.strip():
                continue
            try:
                event = json.loads(line)
            except json.JSONDecodeError as error:
                raise ValueError(f"Invalid JSON in {trace_path} at line {line_number}") from error
            if not isinstance(event, dict):
                raise ValueError(f"Expected an object in {trace_path} at line {line_number}")
            events.append(event)
    return events


def _policy(name: str, *, seed: int) -> Any:
    if name == "no_prefetch":
        return NoPrefetchPolicy()
    if name == "heuristic":
        return SequentialPolicy()
    if name == "rl":
        return QLearningAgent(seed=seed)
    raise ValueError("policy must be one of: no_prefetch, heuristic, rl")


def run_trace_pipeline(
    trace_path: str | Path,
    *,
    policy: str = "rl",
    registered_files: Mapping[str, str | Path] | None = None,
    decision_log_path: str | Path | None = None,
    prefetch_log_path: str | Path | None = None,
    model_path: str | Path | None = None,
    dry_run: bool = True,
    seed: int = 0,
    extractor: FeatureExtractor | None = None,
) -> PipelineResult:
    """Replay a trace and optionally execute file-backed candidates safely.

    ``registered_files`` is required for actual candidate execution. It maps
    logical feature ``file_id`` values to paths approved by ``FileRegistry``.
    """
    source = Path(trace_path)
    events = _read_events(source)
    feature_extractor = extractor or FeatureExtractor()
    snapshots = feature_extractor.extract(events)
    selected = 0
    rejected = 0
    executor_count = 0
    decision_path = Path(decision_log_path) if decision_log_path else None
    prefetch_path = Path(prefetch_log_path) if prefetch_log_path else None
    if decision_path:
        decision_path.parent.mkdir(parents=True, exist_ok=True)
    if prefetch_path:
        prefetch_path.parent.mkdir(parents=True, exist_ok=True)
        prefetch_path.write_text("", encoding="utf-8")

    decisions = (
        QLearningAgent.load(model_path, seed=seed)
        if policy == "rl" and model_path is not None
        else _policy(policy, seed=seed)
    )
    registry = FileRegistry()
    try:
        for file_id, path in (registered_files or {}).items():
            registry.register(file_id, path)
        with SafePrefetchExecutor(
            registry,
            dry_run=dry_run,
            log_path=prefetch_path,
        ) as executor:
            with (
                decision_path.open("w", encoding="utf-8")
                if decision_path
                else nullcontext()
            ) as decision_stream:
                for snapshot in snapshots:
                    data = snapshot.to_dict()
                    decision = decisions.decide(data) if hasattr(decisions, "decide") else decisions.choose_action(data, explore=False)
                    action = decision_to_action(decision, data["candidates"], request_id=f"trace-{executor_count + 1:08d}")
                    result = None
                    if action is not None:
                        selected += 1
                        executor_count += 1
                        result = executor.execute(action)
                        if result.status == "REJECTED":
                            rejected += 1
                    if decision_stream:
                        decision_stream.write(json.dumps({
                            "timestamp_ns": snapshot.timestamp_ns,
                            "stream_id": snapshot.stream_id,
                            "policy": policy,
                            "action": decision.action,
                            "reason": decision.reason,
                            "executor_result": result.to_dict() if result else None,
                        }, sort_keys=True) + "\n")
    finally:
        registry.close()
    return PipelineResult(
        snapshot_count=len(snapshots),
        decision_count=len(snapshots),
        executor_count=executor_count,
        selected_count=selected,
        rejected_count=rejected,
        policy=policy,
        decision_log_path=decision_path,
        prefetch_log_path=prefetch_path,
    )
def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("trace", type=Path)
    parser.add_argument("--policy", choices=("no_prefetch", "heuristic", "rl"), default="rl")
    parser.add_argument("--decision-log", type=Path)
    parser.add_argument("--prefetch-log", type=Path)
    parser.add_argument("--model", type=Path, help="Trained RL JSON checkpoint.")
    parser.add_argument("--file", action="append", metavar="FILE_ID=PATH", default=[])
    parser.add_argument("--live", action="store_true", help="Issue advisory calls instead of dry-run.")
    parser.add_argument("--seed", type=int, default=0)
    args = parser.parse_args()
    files = {}
    for item in args.file:
        if "=" not in item:
            parser.error("--file must use FILE_ID=PATH")
        file_id, path = item.split("=", 1)
        if not file_id or not path:
            parser.error("--file must use FILE_ID=PATH")
        files[file_id] = path
    result = run_trace_pipeline(
        args.trace,
        policy=args.policy,
        registered_files=files,
        decision_log_path=args.decision_log,
        prefetch_log_path=args.prefetch_log,
        model_path=args.model,
        dry_run=not args.live,
        seed=args.seed,
    )
    print(json.dumps(result.__dict__, default=str, sort_keys=True))


if __name__ == "__main__":
    main()
