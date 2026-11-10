"""Input normalization for the feature-engineering pipeline.

The collector's block_address/sector fields use Linux's 512-byte sector unit.
File offsets, when supplied by a trusted correlation layer, are byte offsets.
"""

from __future__ import annotations

import math
from dataclasses import asdict, dataclass
from typing import Any, Mapping


SECTOR_SIZE_BYTES = 512
DEFAULT_PAGE_SIZE = 4096
SUPPORTED_EVENTS = {"block_bio_queue", "block_rq_issue", "block_rq_complete"}


class EventValidationError(ValueError):
    """Raised when an event selected for feature extraction is malformed."""


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _optional_int(value: Any, field: str) -> int | None:
    if value is None:
        return None
    if not _is_int(value):
        raise EventValidationError(f"{field} must be an integer or null")
    return value


def _nonempty_string(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def _timestamp_ns(event: Mapping[str, Any]) -> int:
    value = event.get("timestamp_ns")
    if value is not None:
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise EventValidationError("timestamp_ns must be numeric")
        if not math.isfinite(float(value)) or value < 0:
            raise EventValidationError("timestamp_ns must be finite and non-negative")
        return int(round(value))

    seconds = event.get("timestamp")
    if seconds is None or isinstance(seconds, bool) or not isinstance(seconds, (int, float)):
        raise EventValidationError("event requires timestamp_ns or timestamp")
    if not math.isfinite(float(seconds)) or seconds < 0:
        raise EventValidationError("timestamp must be finite and non-negative")
    return int(round(float(seconds) * 1_000_000_000))


def _operation(event: Mapping[str, Any]) -> str:
    value = event.get("operation")
    if value is not None:
        operation = str(value).strip().upper()
        if operation in {"R", "READ"}:
            return "READ"
        if operation in {"W", "WRITE"}:
            return "WRITE"
        if operation in {"OTHER", "FLUSH", "DISCARD"}:
            return "OTHER"
        raise EventValidationError(f"unsupported operation value: {value!r}")

    rwbs = str(event.get("rwbs", "")).upper()
    has_read = "R" in rwbs
    has_write = "W" in rwbs
    if has_read and not has_write:
        return "READ"
    if has_write and not has_read:
        return "WRITE"
    return "OTHER"


@dataclass(frozen=True)
class NormalizedAccess:
    """One read request in a stable byte-addressed representation."""

    timestamp_ns: int
    operation: str
    stream_id: str
    address_bytes: int
    size_bytes: int
    device: str | None
    file_id: str | None
    file_offset: int | None
    block_address_sectors: int | None
    sequence: int | None
    workload_id: str | None
    event: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def normalize_event(
    event: Mapping[str, Any],
    *,
    preferred_event: str = "block_rq_issue",
) -> NormalizedAccess | None:
    """Convert one collector event to a read access, or return ``None``.

    Only ``block_rq_issue`` is selected by default. This avoids counting both
    ``block_bio_queue`` and ``block_rq_issue`` for the same logical I/O.
    Completion events and writes are ignored. Set ``preferred_event`` only
    when the input trace deliberately contains a different single event layer.
    """
    if not isinstance(event, Mapping):
        raise EventValidationError("each event must be a JSON object / mapping")

    event_name = event.get("event")
    if event_name not in SUPPORTED_EVENTS:
        raise EventValidationError(f"unsupported or missing event type: {event_name!r}")
    if event_name != preferred_event:
        return None

    operation = _operation(event)
    if operation != "READ":
        return None

    timestamp_ns = _timestamp_ns(event)

    size = event.get("size_bytes")
    if size is None:
        size = event.get("bytes")
    if size is None:
        sectors = event.get("nr_sectors")
        if sectors is not None:
            sectors = _optional_int(sectors, "nr_sectors")
            size = sectors * SECTOR_SIZE_BYTES
    if not _is_int(size) or size <= 0:
        raise EventValidationError("read event requires a positive integer size_bytes/bytes")

    raw_file_id = _nonempty_string(event.get("file_id"))
    file_offset = _optional_int(event.get("file_offset"), "file_offset")
    if file_offset is not None and file_offset < 0:
        raise EventValidationError("file_offset must be non-negative")
    # A file stream is usable only when both parts of the file-level identity
    # are available. A file_id alone is not enough to infer a byte range.
    file_id = raw_file_id if raw_file_id is not None and file_offset is not None else None
    if file_id is None:
        file_offset = None

    device = _nonempty_string(event.get("device"))
    if device is None:
        major = event.get("device_major")
        minor = event.get("device_minor")
        if major is not None and minor is not None:
            major = _optional_int(major, "device_major")
            minor = _optional_int(minor, "device_minor")
            device = f"{major}:{minor}"

    block_address = event.get("block_address")
    if block_address is None:
        block_address = event.get("sector")
    block_address = _optional_int(block_address, "block_address/sector")
    if block_address is not None and block_address < 0:
        raise EventValidationError("block_address/sector must be non-negative")

    if file_id is not None:
        stream_id = f"file:{file_id}"
        address_bytes = file_offset  # file-relative byte offset
    else:
        if device is None or block_address is None:
            raise EventValidationError(
                "read event needs file_id + file_offset or device + block_address/sector"
            )
        stream_id = f"device:{device}"
        address_bytes = block_address * SECTOR_SIZE_BYTES

    sequence = _optional_int(event.get("sequence"), "sequence")
    workload_id = _nonempty_string(event.get("workload_id"))

    return NormalizedAccess(
        timestamp_ns=timestamp_ns,
        operation=operation,
        stream_id=stream_id,
        address_bytes=address_bytes,
        size_bytes=size,
        device=device,
        file_id=file_id,
        file_offset=file_offset,
        block_address_sectors=block_address,
        sequence=sequence,
        workload_id=workload_id,
        event=str(event_name),
    )
