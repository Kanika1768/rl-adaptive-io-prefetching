"""Streaming feature extraction and deterministic trace replay."""

from __future__ import annotations

import json
import math
from collections import deque
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable, Mapping

from .history import AccessRecord, calculate_history_features, trim_history
from .predictor import CandidateGenerator
from .schema import DEFAULT_PAGE_SIZE, NormalizedAccess, normalize_event


STATE_VECTOR_ORDER = (
    "sequentiality",
    "read_frequency",
    "page_frequency",
    "recency",
    "reuse_distance",
    "interarrival",
    "working_set",
    "candidate_count",
    "recency_missing",
    "reuse_distance_missing",
    "interarrival_missing",
)


@dataclass(frozen=True)
class NormalizationConfig:
    """Fixed scales for deterministic [0, 1] RL input normalization."""

    frequency_scale: float = 32.0
    page_frequency_scale: float = 8.0
    recency_scale_ms: float = 10_000.0
    reuse_distance_scale_pages: float = 256.0
    interarrival_scale_ms: float = 1_000.0
    working_set_scale_bytes: float = 16 * 1024 * 1024
    candidate_count_scale: float = 4.0

    def __post_init__(self) -> None:
        for name, value in self.__dict__.items():
            if not math.isfinite(value) or value <= 0:
                raise ValueError(f"{name} must be a positive finite number")


@dataclass(frozen=True)
class FeatureSnapshot:
    timestamp_ns: int
    stream_id: str
    access: dict[str, Any]
    features: dict[str, Any]
    candidates: tuple[dict[str, Any], ...]
    block_predictions: tuple[dict[str, Any], ...]
    rl_state: dict[str, Any]

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": 1,
            "timestamp_ns": self.timestamp_ns,
            "stream_id": self.stream_id,
            "access": dict(self.access),
            "features": dict(self.features),
            "candidates": [dict(item) for item in self.candidates],
            "block_predictions": [dict(item) for item in self.block_predictions],
            "rl_state": dict(self.rl_state),
        }


class FeatureExtractor:
    """Extract workload features from normalized collector events.

    Histories are isolated by file ID when file_id + file_offset are known;
    otherwise they are isolated by block device. Only READ events at
    ``block_rq_issue`` are consumed by default, avoiding double-counting the
    collector's bio-queue and request-issue observations.
    """

    def __init__(
        self,
        *,
        history_window_seconds: float = 10.0,
        max_history: int = 256,
        page_size: int = DEFAULT_PAGE_SIZE,
        preferred_event: str = "block_rq_issue",
        max_candidates: int = 4,
        max_prefetch_bytes: int = 65536,
        prefetch_chunk_bytes: int | None = None,
        min_sequential_run: int = 2,
        file_sizes: Mapping[str, int] | None = None,
        normalization: NormalizationConfig | None = None,
    ) -> None:
        if not math.isfinite(history_window_seconds) or history_window_seconds <= 0:
            raise ValueError("history_window_seconds must be positive and finite")
        if not isinstance(max_history, int) or isinstance(max_history, bool) or max_history < 2:
            raise ValueError("max_history must be an integer of at least 2")
        if not isinstance(page_size, int) or isinstance(page_size, bool) or page_size <= 0:
            raise ValueError("page_size must be a positive integer")
        if preferred_event not in {"block_rq_issue", "block_bio_queue"}:
            raise ValueError("preferred_event must be block_rq_issue or block_bio_queue")

        self.history_window_ns = int(history_window_seconds * 1_000_000_000)
        self.max_history = int(max_history)
        self.page_size = int(page_size)
        self.preferred_event = preferred_event
        self.normalization = normalization or NormalizationConfig()
        self.generator = CandidateGenerator(
            page_size=page_size,
            max_candidates=max_candidates,
            max_prefetch_bytes=max_prefetch_bytes,
            prefetch_chunk_bytes=prefetch_chunk_bytes,
            min_sequential_run=min_sequential_run,
            file_sizes=file_sizes,
        )
        self._histories: dict[str, deque[AccessRecord]] = {}
        self._last_timestamps: dict[str, int] = {}

    def reset(self, stream_id: str | None = None) -> None:
        """Clear all histories, or just one stream's history."""
        if stream_id is None:
            self._histories.clear()
            self._last_timestamps.clear()
        else:
            self._histories.pop(stream_id, None)
            self._last_timestamps.pop(stream_id, None)

    def observe(self, event: Mapping[str, Any]) -> FeatureSnapshot | None:
        """Process one event. Return a snapshot for selected read requests."""
        access = normalize_event(event, preferred_event=self.preferred_event)
        if access is None:
            return None

        previous_timestamp = self._last_timestamps.get(access.stream_id)
        if previous_timestamp is not None and access.timestamp_ns < previous_timestamp:
            raise ValueError(
                f"events for {access.stream_id} must be chronological; "
                f"got {access.timestamp_ns} after {previous_timestamp}"
            )

        history = self._histories.setdefault(access.stream_id, deque())
        current = AccessRecord.from_access(access, self.page_size)
        trim_history(
            history,
            current_timestamp_ns=current.timestamp_ns,
            window_ns=self.history_window_ns,
            max_entries=self.max_history - 1,
        )
        history.append(current)
        # Retain no more than max_history after appending the current record.
        while len(history) > self.max_history:
            history.popleft()

        features, sequential_run_length = calculate_history_features(
            history, current, page_size=self.page_size
        )
        candidates, block_predictions = self.generator.generate(
            list(history), current, sequential_run_length
        )
        rl_state = self._build_rl_state(features, len(candidates))

        self._last_timestamps[access.stream_id] = access.timestamp_ns
        return FeatureSnapshot(
            timestamp_ns=access.timestamp_ns,
            stream_id=access.stream_id,
            access=access.to_dict(),
            features=features,
            candidates=tuple(item.to_dict() for item in candidates),
            block_predictions=tuple(item.to_dict() for item in block_predictions),
            rl_state=rl_state,
        )

    def extract(
        self,
        events: Iterable[Mapping[str, Any]],
        *,
        sort_events: bool = True,
        reset: bool = True,
    ) -> list[FeatureSnapshot]:
        """Replay events and return one snapshot per selected read event.

        Sorting is by timestamp_ns (or timestamp seconds), then sequence when
        available. Use ``sort_events=False`` for a live already-ordered stream.
        """
        if reset:
            self.reset()
        materialized = list(events)
        if sort_events:
            materialized.sort(key=self._event_sort_key)
        snapshots = []
        for event in materialized:
            snapshot = self.observe(event)
            if snapshot is not None:
                snapshots.append(snapshot)
        return snapshots

    def replay_jsonl(
        self,
        path: str | Path,
        *,
        output_path: str | Path | None = None,
    ) -> list[FeatureSnapshot]:
        """Replay a collector JSONL trace; optionally write feature snapshots."""
        source = Path(path)
        events = []
        with source.open("r", encoding="utf-8") as handle:
            for line_number, line in enumerate(handle, start=1):
                if not line.strip():
                    continue
                try:
                    item = json.loads(line)
                except json.JSONDecodeError as error:
                    raise ValueError(
                        f"Invalid JSON in {source} at line {line_number}: {error}"
                    ) from error
                if not isinstance(item, dict):
                    raise ValueError(
                        f"Expected a JSON object in {source} at line {line_number}"
                    )
                events.append(item)

        snapshots = self.extract(events)
        if output_path is not None:
            destination = Path(output_path)
            destination.parent.mkdir(parents=True, exist_ok=True)
            with destination.open("w", encoding="utf-8") as handle:
                for snapshot in snapshots:
                    handle.write(json.dumps(snapshot.to_dict(), sort_keys=True) + "\n")
        return snapshots

    def _build_rl_state(self, features: dict[str, Any], candidate_count: int) -> dict[str, Any]:
        cfg = self.normalization
        recency = features["recency_ms"]
        reuse = features["reuse_distance_pages"]
        interarrival = features["mean_interarrival_ms"]

        normalized = {
            "sequentiality": _clamp01(features["sequentiality"]),
            "read_frequency": _clamp01(features["recent_read_frequency"] / cfg.frequency_scale),
            "page_frequency": _clamp01(features["current_page_frequency"] / cfg.page_frequency_scale),
            "recency": _clamp01(recency / cfg.recency_scale_ms) if recency is not None else 0.0,
            "reuse_distance": (
                _clamp01(reuse / cfg.reuse_distance_scale_pages) if reuse is not None else 0.0
            ),
            "interarrival": (
                _clamp01(interarrival / cfg.interarrival_scale_ms)
                if interarrival is not None else 0.0
            ),
            "working_set": _clamp01(
                features["estimated_working_set_bytes"] / cfg.working_set_scale_bytes
            ),
            "candidate_count": _clamp01(candidate_count / cfg.candidate_count_scale),
            "recency_missing": 1.0 if recency is None else 0.0,
            "reuse_distance_missing": 1.0 if reuse is None else 0.0,
            "interarrival_missing": 1.0 if interarrival is None else 0.0,
        }
        state_vector = [float(normalized[name]) for name in STATE_VECTOR_ORDER]
        return {
            "schema_version": 1,
            "sequentiality": features["sequentiality"],
            "recent_read_frequency": features["recent_read_frequency"],
            "current_page_frequency": features["current_page_frequency"],
            "mean_interarrival_ms": features["mean_interarrival_ms"],
            "estimated_working_set_bytes": features["estimated_working_set_bytes"],
            "recency_ms": features["recency_ms"],
            "reuse_distance_pages": features["reuse_distance_pages"],
            # Feature engineering cannot know the executor's current queue.
            # Member 3 / the integration layer supplies this at decision time.
            "outstanding_prefetch_bytes": None,
            "candidate_count": candidate_count,
            "normalized": normalized,
            "state_vector_order": list(STATE_VECTOR_ORDER),
            "state_vector": state_vector,
        }

    @staticmethod
    def _event_sort_key(event: Mapping[str, Any]) -> tuple[int, int]:
        if not isinstance(event, Mapping):
            raise ValueError("each event must be a JSON object / mapping")
        if event.get("timestamp_ns") is not None:
            timestamp = event["timestamp_ns"]
            if isinstance(timestamp, bool) or not isinstance(timestamp, (int, float)):
                raise ValueError("timestamp_ns must be numeric")
            timestamp_ns = int(round(timestamp))
        elif event.get("timestamp") is not None:
            timestamp = event["timestamp"]
            if isinstance(timestamp, bool) or not isinstance(timestamp, (int, float)):
                raise ValueError("timestamp must be numeric")
            timestamp_ns = int(round(float(timestamp) * 1_000_000_000))
        else:
            raise ValueError("events require timestamp_ns or timestamp for replay sorting")
        sequence = event.get("sequence")
        sequence_key = sequence if isinstance(sequence, int) and not isinstance(sequence, bool) else -1
        return timestamp_ns, sequence_key


def _clamp01(value: float) -> float:
    return min(1.0, max(0.0, float(value)))


def replay_jsonl(
    trace_path: str | Path,
    *,
    output_path: str | Path | None = None,
    **extractor_options: Any,
) -> list[FeatureSnapshot]:
    """Convenience function for one-shot JSONL replay."""
    return FeatureExtractor(**extractor_options).replay_jsonl(
        trace_path, output_path=output_path
    )
