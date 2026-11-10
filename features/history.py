"""Rolling per-file/per-device access history and workload statistics."""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass
from typing import Deque, Iterable

from .schema import NormalizedAccess


@dataclass(frozen=True)
class AccessRecord:
    timestamp_ns: int
    address_bytes: int
    size_bytes: int
    page_index: int
    file_id: str | None
    file_offset: int | None
    device: str | None
    block_address_sectors: int | None
    sequence: int | None
    workload_id: str | None

    @classmethod
    def from_access(cls, access: NormalizedAccess, page_size: int) -> "AccessRecord":
        return cls(
            timestamp_ns=access.timestamp_ns,
            address_bytes=access.address_bytes,
            size_bytes=access.size_bytes,
            page_index=access.address_bytes // page_size,
            file_id=access.file_id,
            file_offset=access.file_offset,
            device=access.device,
            block_address_sectors=access.block_address_sectors,
            sequence=access.sequence,
            workload_id=access.workload_id,
        )

    @property
    def end_bytes(self) -> int:
        return self.address_bytes + self.size_bytes


def pages_touched(record: AccessRecord, page_size: int) -> range:
    """Return page indexes overlapped by this access (end is exclusive)."""
    first = record.address_bytes // page_size
    last = (record.end_bytes - 1) // page_size
    return range(first, last + 1)


def trim_history(
    records: Deque[AccessRecord],
    *,
    current_timestamp_ns: int,
    window_ns: int,
    max_entries: int,
) -> None:
    cutoff = current_timestamp_ns - window_ns
    while records and records[0].timestamp_ns < cutoff:
        records.popleft()
    while len(records) > max_entries:
        records.popleft()


def calculate_history_features(
    records: Iterable[AccessRecord],
    current: AccessRecord,
    *,
    page_size: int,
) -> tuple[dict, int]:
    """Calculate rolling features after ``current`` has entered ``records``.

    Returns ``(features, sequential_run_length)``. Reuse distance is the number
    of distinct 4 KiB pages touched since the previous access to the current
    access's starting page. ``None`` means that page has not appeared in the
    active history window before.
    """
    items = list(records)
    if not items or items[-1] != current:
        raise ValueError("current access must be the final history record")

    previous = items[-2] if len(items) >= 2 else None
    interarrival_ns = (
        current.timestamp_ns - previous.timestamp_ns if previous is not None else None
    )

    # Reuse distance and recency are measured against the previous access to
    # the same starting page within the active rolling window.
    previous_page_position = None
    for index in range(len(items) - 2, -1, -1):
        if items[index].page_index == current.page_index:
            previous_page_position = index
            break

    if previous_page_position is None:
        recency_ns = None
        reuse_distance_pages = None
    else:
        recency_ns = current.timestamp_ns - items[previous_page_position].timestamp_ns
        intervening_pages = set()
        for record in items[previous_page_position + 1 : -1]:
            intervening_pages.update(pages_touched(record, page_size))
        reuse_distance_pages = len(intervening_pages)

    transition_count = max(0, len(items) - 1)
    sequential_transitions = sum(
        1
        for left, right in zip(items, items[1:])
        if left.end_bytes == right.address_bytes
    )
    sequentiality = (
        sequential_transitions / transition_count if transition_count else 0.0
    )

    sequential_run_length = 0
    for left, right in zip(reversed(items[:-1]), reversed(items[1:])):
        if left.end_bytes == right.address_bytes:
            sequential_run_length += 1
        else:
            break

    interarrival_values_ms = [
        (right.timestamp_ns - left.timestamp_ns) / 1_000_000.0
        for left, right in zip(items, items[1:])
        if right.timestamp_ns >= left.timestamp_ns
    ]
    mean_interarrival_ms = (
        sum(interarrival_values_ms) / len(interarrival_values_ms)
        if interarrival_values_ms
        else None
    )

    working_set_pages = set()
    for record in items:
        working_set_pages.update(pages_touched(record, page_size))

    elapsed_seconds = (
        (items[-1].timestamp_ns - items[0].timestamp_ns) / 1_000_000_000.0
        if len(items) >= 2
        else 0.0
    )

    features = {
        "sequentiality": float(sequentiality),
        "sequential_transitions": sequential_transitions,
        "transition_count": transition_count,
        "sequential_run_length": sequential_run_length,
        "recent_read_frequency": len(items),
        "current_page_frequency": sum(
            1 for record in items if record.page_index == current.page_index
        ),
        "recent_read_frequency_per_second": (
            len(items) / elapsed_seconds if elapsed_seconds > 0 else None
        ),
        "recency_ms": recency_ns / 1_000_000.0 if recency_ns is not None else None,
        "reuse_distance_pages": reuse_distance_pages,
        "interarrival_ms": (
            interarrival_ns / 1_000_000.0 if interarrival_ns is not None else None
        ),
        "mean_interarrival_ms": mean_interarrival_ms,
        "working_set_pages": len(working_set_pages),
        "estimated_working_set_bytes": len(working_set_pages) * page_size,
        "access_size_bytes": current.size_bytes,
    }
    return features, sequential_run_length
