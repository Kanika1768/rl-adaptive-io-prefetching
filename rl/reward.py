"""Outcome-based reward calculation for delayed executor feedback."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Mapping


@dataclass(frozen=True)
class RewardConfig:
    useful_byte_reward: float = 1.0
    wasted_byte_penalty: float = 0.25
    latency_ms_penalty: float = 0.01
    rejected_penalty: float = 1.0
    error_penalty: float = 2.0


def calculate_reward(
    result: Mapping[str, Any] | None,
    *,
    config: RewardConfig | None = None,
    demand_latency_ms: float | None = None,
) -> float:
    """Calculate a finite reward from an executor result and observed outcome."""
    cfg = config or RewardConfig()
    if result is None:
        return 0.0
    status = str(result.get("status", "")).upper()
    useful = float(result.get("useful_bytes") or 0)
    wasted = float(result.get("wasted_bytes") or 0)
    reward = useful * cfg.useful_byte_reward - wasted * cfg.wasted_byte_penalty
    if demand_latency_ms is not None:
        reward -= max(0.0, float(demand_latency_ms)) * cfg.latency_ms_penalty
    if status == "REJECTED":
        reward -= cfg.rejected_penalty
    elif status == "ERROR":
        reward -= cfg.error_penalty
    return reward
