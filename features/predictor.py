"""Deterministic next-range prediction from sequential, stride and transition patterns."""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from typing import Mapping, Sequence

from .history import AccessRecord


@dataclass(frozen=True)
class Candidate:
    """A candidate range. File candidates are compatible with the file executor."""

    file_id: str
    offset_bytes: int
    length_bytes: int
    confidence: float
    reason: str
    candidate_id: str
    rank: int = 0

    def to_dict(self) -> dict:
        return {
            "candidate_id": self.candidate_id,
            "file_id": self.file_id,
            "offset_bytes": self.offset_bytes,
            "length_bytes": self.length_bytes,
            "confidence": self.confidence,
            "reason": self.reason,
            "rank": self.rank,
        }


@dataclass(frozen=True)
class BlockPrediction:
    """Device-address prediction for analysis only; never an executor action."""

    device: str
    block_address: int  # Linux 512-byte sectors
    length_bytes: int
    confidence: float
    reason: str

    def to_dict(self) -> dict:
        return {
            "device": self.device,
            "block_address": self.block_address,
            "length_bytes": self.length_bytes,
            "confidence": self.confidence,
            "reason": self.reason,
            "executable": False,
        }


class CandidateGenerator:
    """Generate ranked file ranges and non-executable block predictions."""

    def __init__(
        self,
        *,
        page_size: int = 4096,
        max_candidates: int = 4,
        max_prefetch_bytes: int = 65536,
        prefetch_chunk_bytes: int | None = None,
        min_sequential_run: int = 2,
        file_sizes: Mapping[str, int] | None = None,
    ) -> None:
        if page_size <= 0 or max_candidates <= 0 or max_prefetch_bytes <= 0:
            raise ValueError("page_size, max_candidates and max_prefetch_bytes must be positive")
        if min_sequential_run < 1:
            raise ValueError("min_sequential_run must be at least 1")
        if prefetch_chunk_bytes is not None and (
            not isinstance(prefetch_chunk_bytes, int)
            or isinstance(prefetch_chunk_bytes, bool)
            or prefetch_chunk_bytes <= 0
        ):
            raise ValueError("prefetch_chunk_bytes must be a positive integer or None")
        self.page_size = int(page_size)
        self.max_candidates = int(max_candidates)
        self.max_prefetch_bytes = int(max_prefetch_bytes)
        self.prefetch_chunk_bytes = prefetch_chunk_bytes
        self.min_sequential_run = int(min_sequential_run)
        self.file_sizes = dict(file_sizes or {})
        for file_id, size in self.file_sizes.items():
            if (not isinstance(file_id, str) or not file_id.strip()
                    or not isinstance(size, int) or isinstance(size, bool) or size < 0):
                raise ValueError("file_sizes must map non-empty string file IDs to non-negative integers")

    def generate(
        self,
        records: Sequence[AccessRecord],
        current: AccessRecord,
        sequential_run_length: int,
    ) -> tuple[list[Candidate], list[BlockPrediction]]:
        if not records:
            return [], []

        file_candidates: list[Candidate] = []
        block_candidates: list[BlockPrediction] = []
        chunk_size = min(
            self.max_prefetch_bytes,
            self.prefetch_chunk_bytes
            or max(self.page_size, min(current.size_bytes, self.max_prefetch_bytes)),
        )

        # 1) Sequential continuation: only infer a forward range after a stable
        # contiguous run. Candidate length is bounded by the configured budget.
        if sequential_run_length >= self.min_sequential_run:
            base_confidence = min(0.98, 0.58 + 0.08 * sequential_run_length)
            next_offset = current.end_bytes
            for distance in range(self.max_candidates):
                offset = next_offset + distance * chunk_size
                confidence = max(0.05, base_confidence * (0.88 ** distance))
                self._add_prediction(
                    file_candidates,
                    block_candidates,
                    current,
                    offset,
                    chunk_size,
                    confidence,
                    "sequential_pattern",
                )

        # 2) Fixed positive stride: two or more matching recent address deltas.
        starts = [record.address_bytes for record in records[-4:]]
        if len(starts) >= 3:
            deltas = [right - left for left, right in zip(starts, starts[1:])]
            if deltas[-1] > 0 and deltas[-1] == deltas[-2]:
                stride = deltas[-1]
                predicted_offset = current.address_bytes + stride
                stride_length = min(chunk_size, self.max_prefetch_bytes)
                self._add_prediction(
                    file_candidates,
                    block_candidates,
                    current,
                    predicted_offset,
                    stride_length,
                    0.68,
                    "stride_pattern",
                )

        # 3) Repeated transition: predict the most frequent successor page of
        # the current page in this active history window.
        page_transitions: Counter[int] = Counter()
        for left, right in zip(records, records[1:]):
            if left.page_index == current.page_index:
                page_transitions[right.page_index] += 1
        total_transitions = sum(page_transitions.values())
        if total_transitions >= 1:
            for page, count in sorted(
                page_transitions.items(), key=lambda item: (-item[1], item[0])
            )[: self.max_candidates]:
                predicted_offset = page * self.page_size
                self._add_prediction(
                    file_candidates,
                    block_candidates,
                    current,
                    predicted_offset,
                    self.page_size,
                    count / total_transitions,
                    "repeated_transition",
                )

        ranked_files = self._rank_and_limit(file_candidates)
        # Block-level predictions are intentionally diagnostic only. The
        # current executor accepts registered file IDs and byte offsets.
        deduplicated_blocks: dict[tuple[str, int, int], BlockPrediction] = {}
        for item in block_candidates:
            key = (item.device, item.block_address, item.length_bytes)
            existing = deduplicated_blocks.get(key)
            if existing is None or item.confidence > existing.confidence:
                deduplicated_blocks[key] = item
        ranked_blocks = sorted(
            deduplicated_blocks.values(),
            key=lambda item: (-item.confidence, item.block_address, item.reason),
        )[: self.max_candidates]
        return ranked_files, ranked_blocks

    def _add_prediction(
        self,
        file_candidates: list[Candidate],
        block_candidates: list[BlockPrediction],
        current: AccessRecord,
        offset_bytes: int,
        length_bytes: int,
        confidence: float,
        reason: str,
    ) -> None:
        if offset_bytes < 0 or length_bytes <= 0:
            return
        # Do not suggest bytes that overlap the demand range just observed.
        if offset_bytes < current.end_bytes and offset_bytes + length_bytes > current.address_bytes:
            return
        confidence = min(1.0, max(0.0, float(confidence)))

        if current.file_id is not None:
            file_size = self.file_sizes.get(current.file_id)
            if file_size is not None:
                if offset_bytes >= file_size:
                    return
                length_bytes = min(length_bytes, file_size - offset_bytes)
            if length_bytes <= 0:
                return
            candidate_id = f"{current.file_id}:{offset_bytes}:{length_bytes}"
            file_candidates.append(
                Candidate(
                    file_id=current.file_id,
                    offset_bytes=offset_bytes,
                    length_bytes=length_bytes,
                    confidence=confidence,
                    reason=reason,
                    candidate_id=candidate_id,
                )
            )
            return

        if current.device is not None:
            # Block prediction uses the same byte-addressed internal unit, then
            # converts back to the collector's 512-byte sector convention.
            block_candidates.append(
                BlockPrediction(
                    device=current.device,
                    block_address=offset_bytes // 512,
                    length_bytes=length_bytes,
                    confidence=confidence,
                    reason=reason,
                )
            )

    def _rank_and_limit(self, candidates: list[Candidate]) -> list[Candidate]:
        deduplicated: dict[tuple[str, int, int], Candidate] = {}
        for item in candidates:
            key = (item.file_id, item.offset_bytes, item.length_bytes)
            existing = deduplicated.get(key)
            if existing is None or item.confidence > existing.confidence:
                deduplicated[key] = item
        ordered = sorted(
            deduplicated.values(),
            key=lambda item: (-item.confidence, item.offset_bytes, item.reason),
        )
        return [
            Candidate(
                file_id=item.file_id,
                offset_bytes=item.offset_bytes,
                length_bytes=item.length_bytes,
                confidence=item.confidence,
                reason=item.reason,
                candidate_id=item.candidate_id,
                rank=index,
            )
            for index, item in enumerate(ordered[: self.max_candidates], start=1)
        ]
