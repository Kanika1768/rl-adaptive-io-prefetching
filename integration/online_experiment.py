"""Run a real file workload with online feature extraction and prefetching."""

from __future__ import annotations

import argparse
import ctypes
import json
import mmap
import os
import random
import sys
import time
from pathlib import Path
from typing import Any

from features import FeatureExtractor
from prefetch import FileRegistry, SafePrefetchExecutor
from rl import (
    AdaptiveSequentialPolicy,
    NoPrefetchPolicy,
    QLearningAgent,
    PolicyDecision,
    SequentialPolicy,
    decision_to_action,
)


def _resident_pages(
    fd: int, offset: int, length: int, file_size: int
) -> list[tuple[int, int, bool]] | None:
    """Return page-aligned residency observations, or None when unavailable."""
    if not sys.platform.startswith("linux") or length <= 0 or offset >= file_size:
        return None

    try:
        page_size = os.sysconf("SC_PAGE_SIZE")
        aligned_offset = offset - offset % page_size
        end_offset = min(file_size, offset + length)
        mapping_length = end_offset - aligned_offset
        page_count = (mapping_length + page_size - 1) // page_size
        mincore = ctypes.CDLL(None, use_errno=True).mincore
        mincore.argtypes = (
            ctypes.c_void_p,
            ctypes.c_size_t,
            ctypes.POINTER(ctypes.c_ubyte),
        )
        mincore.restype = ctypes.c_int

        with mmap.mmap(
            fd,
            mapping_length,
            access=mmap.ACCESS_COPY,
            offset=aligned_offset,
        ) as mapped:
            address = ctypes.addressof(ctypes.c_char.from_buffer(mapped))
            vector = (ctypes.c_ubyte * page_count)()
            if mincore(address, mapping_length, vector) != 0:
                return None
            return [
                (
                    aligned_offset + index * page_size,
                    min(aligned_offset + (index + 1) * page_size, file_size),
                    bool(vector[index] & 1),
                )
                for index in range(page_count)
            ]
    except (AttributeError, BufferError, OSError, ValueError):
        return None


def _merge_intervals(intervals: list[tuple[int, int]]) -> list[tuple[int, int]]:
    merged: list[tuple[int, int]] = []
    for start, end in sorted(intervals):
        if not merged or start > merged[-1][1]:
            merged.append((start, end))
        else:
            merged[-1] = (merged[-1][0], max(merged[-1][1], end))
    return merged


def _nonresident_prefetch_ranges(
    offset: int,
    length: int,
    resident_pages: list[tuple[int, int, bool]] | None,
) -> list[tuple[int, int]] | None:
    """Return requested byte ranges on pages that were not resident."""
    if resident_pages is None:
        return None
    request_end = offset + length
    return _merge_intervals([
        (max(offset, page_start), min(request_end, page_end))
        for page_start, page_end, is_resident in resident_pages
        if not is_resident
        and max(offset, page_start) < min(request_end, page_end)
    ])


def _count_new_useful_bytes(
    offset: int,
    read_bytes: int,
    resident_pages: list[tuple[int, int, bool]] | None,
    prefetch_ranges: list[tuple[int, int]],
    counted_ranges: list[tuple[int, int]],
) -> int | None:
    """Count newly consumed bytes resident in a submitted prefetch range."""
    if resident_pages is None:
        return None
    demand_end = offset + read_bytes
    overlaps = []
    for page_start, page_end, is_resident in resident_pages:
        if not is_resident:
            continue
        page_start = max(offset, page_start)
        page_end = min(demand_end, page_end)
        if page_start >= page_end:
            continue
        for prefetch_start, prefetch_length in prefetch_ranges:
            start = max(page_start, prefetch_start)
            end = min(page_end, prefetch_start + prefetch_length)
            if start < end:
                overlaps.append((start, end))

    new_ranges = _merge_intervals(overlaps)
    previously_counted = _merge_intervals(counted_ranges)
    useful_bytes = sum(end - start for start, end in new_ranges)
    for start, end in new_ranges:
        useful_bytes -= sum(
            max(0, min(end, old_end) - max(start, old_start))
            for old_start, old_end in previously_counted
        )
    counted_ranges[:] = _merge_intervals(previously_counted + new_ranges)
    return useful_bytes


def _policy(name: str, model: Path | None, seed: int, prefetch_every: int) -> Any:
    if name == "no_prefetch":
        return NoPrefetchPolicy()
    if name == "heuristic":
        return SequentialPolicy(prefetch_every=prefetch_every)
    if name == "adaptive":
        return AdaptiveSequentialPolicy(prefetch_every=prefetch_every)
    if model is not None:
        return QLearningAgent.load(model, seed=seed)
    return QLearningAgent(seed=seed)


def _offsets(pattern: str, block_count: int, seed: int) -> list[int]:
    values = list(range(block_count))
    if pattern == "random":
        random.Random(seed).shuffle(values)
    elif pattern == "repeated":
        values = (values[: min(64, block_count)] * 8)[:block_count]
    return values


def _drop_file_cache(stream: Any) -> bool:
    """Request eviction of this file's pages before a comparable run."""
    advise = getattr(os, "posix_fadvise", None)
    dontneed = getattr(os, "POSIX_FADV_DONTNEED", None)
    if advise is None or dontneed is None:
        return False
    advise(stream.fileno(), 0, 0, dontneed)
    return True


def run_online_experiment(
    file_path: str | Path,
    *,
    pattern: str,
    policy: str,
    output_path: str | Path,
    prefetch_log_path: str | Path,
    model_path: str | Path | None = None,
    seed: int = 0,
    dry_run: bool = True,
    cold_cache: bool = True,
    budget_bytes: int = 32 * 1024 * 1024,
    prefetch_every: int = 16,
    prefetch_chunk_bytes: int = 65536,
) -> dict[str, Any]:
    """Run reads and policy decisions in one process and one timeline.

    ``useful_bytes`` counts newly resident prefetched-range bytes that were
    nonresident before a submitted request and resident before demand; this
    residency observation does not prove prefetch causation.
    """
    source = Path(file_path).resolve()
    size = source.stat().st_size
    block_size = 4096
    offsets = _offsets(pattern, size // block_size, seed)
    destination = Path(output_path)
    destination.parent.mkdir(parents=True, exist_ok=True)
    policy_impl = _policy(policy, Path(model_path) if model_path else None, seed, prefetch_every)
    extractor = FeatureExtractor(
        file_sizes={"workload": size},
        page_size=block_size,
        prefetch_chunk_bytes=prefetch_chunk_bytes,
    )
    registry = FileRegistry()
    records: list[dict[str, Any]] = []
    submitted_prefetch_ranges: list[tuple[int, int]] = []
    counted_prefetch_ranges: list[tuple[int, int]] = []
    residency_tracking_available = True
    try:
        registry.register("workload", source)
        with source.open("rb", buffering=0) as cache_stream:
            cache_reset_supported = _drop_file_cache(cache_stream) if cold_cache else False
        with SafePrefetchExecutor(
            registry,
            dry_run=dry_run,
            log_path=prefetch_log_path,
            budget_bytes=budget_bytes,
        ) as executor, source.open("rb", buffering=0) as stream:
            started_run = time.perf_counter_ns()
            for sequence, block in enumerate(offsets):
                offset = block * block_size
                event = {
                    "timestamp_ns": time.time_ns(),
                    "event": "block_rq_issue",
                    "operation": "READ",
                    "file_id": "workload",
                    "file_offset": offset,
                    "size_bytes": block_size,
                    "device": "online",
                    "block_address": block,
                    "sequence": sequence,
                }
                snapshot = extractor.observe(event)
                if snapshot is None:
                    continue
                data = snapshot.to_dict()
                if hasattr(policy_impl, "decide"):
                    decision = policy_impl.decide(data)
                else:
                    decision = policy_impl.choose_action(data, explore=False)
                if (
                    decision.action > 0
                    and prefetch_every > 1
                    and sequence % prefetch_every != 0
                ):
                    decision = PolicyDecision(0, "online_rate_limit")
                action = decision_to_action(
                    decision,
                    data["candidates"],
                    request_id=f"online-{sequence:08d}",
                )
                prefetch_residency = (
                    _resident_pages(
                        stream.fileno(),
                        action.offset_bytes,
                        action.length_bytes,
                        size,
                    )
                    if action is not None
                    else None
                )
                prefetch_result = executor.execute(action) if action else None
                if prefetch_result is not None and prefetch_result.status == "SUBMITTED":
                    new_ranges = _nonresident_prefetch_ranges(
                        action.offset_bytes,
                        action.length_bytes,
                        prefetch_residency,
                    )
                    if new_ranges is None:
                        residency_tracking_available = False
                    else:
                        submitted_prefetch_ranges.extend(new_ranges)
                resident_pages = _resident_pages(
                    stream.fileno(),
                    offset,
                    min(block_size, max(0, size - offset)),
                    size,
                )
                if resident_pages is None:
                    residency_tracking_available = False
                started = time.perf_counter_ns()
                stream.seek(offset)
                read_bytes = len(stream.read(block_size))
                latency_us = (time.perf_counter_ns() - started) // 1000
                useful_bytes = (
                    _count_new_useful_bytes(
                        offset,
                        read_bytes,
                        resident_pages,
                        submitted_prefetch_ranges,
                        counted_prefetch_ranges,
                    )
                    if residency_tracking_available
                    else None
                )
                if hasattr(policy_impl, "observe_outcome"):
                    policy_impl.observe_outcome(decision.action, latency_us)
                records.append({
                    "sequence": sequence,
                    "offset_bytes": offset,
                    "read_bytes": read_bytes,
                    "demand_latency_us": latency_us,
                    "action": decision.action,
                    "reason": decision.reason,
                    "snapshot": data,
                    "prefetch_status": prefetch_result.status if prefetch_result else "NO_PREFETCH",
                    "useful_bytes": useful_bytes,
                    "timestamp_ns": event["timestamp_ns"],
                })
            elapsed_us = (time.perf_counter_ns() - started_run) // 1000
    finally:
        registry.close()
    destination.write_text(
        "".join(json.dumps(record, sort_keys=True) + "\n" for record in records),
        encoding="utf-8",
    )
    return {
        "pattern": pattern,
        "policy": policy,
        "dry_run": dry_run,
        "read_count": len(records),
        "prefetch_decisions": sum(record["action"] > 0 for record in records),
        "average_demand_latency_us": (
            sum(record["demand_latency_us"] for record in records) / len(records)
            if records else None
        ),
        "median_demand_latency_us": (
            sorted(record["demand_latency_us"] for record in records)[len(records) // 2]
            if records else None
        ),
        "wall_time_us": elapsed_us,
        "cache_reset_requested": cold_cache,
        "cache_reset_supported": cache_reset_supported if cold_cache else None,
        "prefetch_budget_bytes": budget_bytes,
        "prefetch_every": prefetch_every,
        "prefetch_chunk_bytes": prefetch_chunk_bytes,
        "output_path": str(destination),
        "prefetch_log_path": str(prefetch_log_path),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("file", type=Path)
    parser.add_argument("--pattern", choices=("sequential", "random", "repeated"), default="sequential")
    parser.add_argument("--policy", choices=("no_prefetch", "heuristic", "adaptive", "rl"), default="adaptive")
    parser.add_argument("--model", type=Path)
    parser.add_argument("--output", type=Path, default=Path("results/online.jsonl"))
    parser.add_argument("--prefetch-log", type=Path, default=Path("results/online-prefetch.jsonl"))
    parser.add_argument("--seed", type=int, default=0)
    parser.add_argument("--live", action="store_true")
    parser.add_argument("--warm-cache", action="store_true", help="Do not request cache eviction.")
    parser.add_argument("--budget-bytes", type=int, default=32 * 1024 * 1024)
    parser.add_argument("--prefetch-every", type=int, default=16)
    parser.add_argument("--prefetch-chunk-bytes", type=int, default=65536)
    args = parser.parse_args()
    print(json.dumps(run_online_experiment(
        args.file,
        pattern=args.pattern,
        policy=args.policy,
        output_path=args.output,
        prefetch_log_path=args.prefetch_log,
        model_path=args.model,
        seed=args.seed,
        dry_run=not args.live,
        cold_cache=not args.warm_cache,
        budget_bytes=args.budget_bytes,
        prefetch_every=args.prefetch_every,
        prefetch_chunk_bytes=args.prefetch_chunk_bytes,
    ), sort_keys=True))


if __name__ == "__main__":
    main()
