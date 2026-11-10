"""Non-learning policies used as evaluation baselines."""

from __future__ import annotations

from typing import Any, Mapping, Sequence

from rl.policy import PolicyDecision, candidate_action


class NoPrefetchPolicy:
    def decide(self, snapshot: Mapping[str, Any]) -> PolicyDecision:
        return PolicyDecision(0, "no_prefetch")


class SequentialPolicy:
    """Prefetch the top-ranked candidate only for sufficiently sequential reads."""

    def __init__(self, min_sequentiality: float = 0.5) -> None:
        if not 0 <= min_sequentiality <= 1:
            raise ValueError("min_sequentiality must be between 0 and 1")
        self.min_sequentiality = min_sequentiality

    def decide(self, snapshot: Mapping[str, Any]) -> PolicyDecision:
        state = snapshot.get("rl_state", snapshot)
        candidates: Sequence[Mapping[str, Any]] = snapshot.get("candidates", ())
        sequentiality = float(state.get("sequentiality", 0.0))
        if sequentiality >= self.min_sequentiality and candidates:
            return PolicyDecision(candidate_action(0), "sequential_pattern")
        return PolicyDecision(0, "insufficient_sequentiality")
