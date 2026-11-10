"""Common action representation shared by RL policies and the executor."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Mapping

from prefetch.validator import PrefetchAction


@dataclass(frozen=True)
class PolicyDecision:
    """A policy action: zero means no prefetch, otherwise a candidate index + 1."""

    action: int
    reason: str

    def __post_init__(self) -> None:
        if isinstance(self.action, bool) or not isinstance(self.action, int) or self.action < 0:
            raise ValueError("action must be a non-negative integer")


def candidate_action(candidate_index: int) -> int:
    """Encode a zero-based candidate index as a policy action."""
    if isinstance(candidate_index, bool) or not isinstance(candidate_index, int) or candidate_index < 0:
        raise ValueError("candidate_index must be a non-negative integer")
    return candidate_index + 1


def decision_to_action(
    decision: PolicyDecision,
    candidates: list[Mapping[str, Any]] | tuple[Mapping[str, Any], ...],
    *,
    request_id: str | None = None,
) -> PrefetchAction | None:
    """Convert a decision to an executor action without inventing target data."""
    if decision.action == 0:
        return None
    index = decision.action - 1
    if index >= len(candidates):
        raise ValueError("policy action does not refer to an available candidate")
    candidate = candidates[index]
    required = ("file_id", "offset_bytes", "length_bytes")
    if any(field not in candidate for field in required):
        raise ValueError("candidate is missing an executor action field")
    return PrefetchAction(
        file_id=str(candidate["file_id"]),
        offset_bytes=candidate["offset_bytes"],
        length_bytes=candidate["length_bytes"],
        request_id=request_id,
    )
