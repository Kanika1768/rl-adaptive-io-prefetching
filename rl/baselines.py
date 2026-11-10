"""Non-learning policies used as evaluation baselines."""

from __future__ import annotations

from typing import Any, Mapping, Sequence

from rl.policy import PolicyDecision, candidate_action


class NoPrefetchPolicy:
    def decide(self, snapshot: Mapping[str, Any]) -> PolicyDecision:
        return PolicyDecision(0, "no_prefetch")


class SequentialPolicy:
    """Prefetch the top-ranked candidate only for sufficiently sequential reads."""

    def __init__(self, min_sequentiality: float = 0.5, prefetch_every: int = 1) -> None:
        if not 0 <= min_sequentiality <= 1:
            raise ValueError("min_sequentiality must be between 0 and 1")
        if isinstance(prefetch_every, bool) or not isinstance(prefetch_every, int) or prefetch_every <= 0:
            raise ValueError("prefetch_every must be a positive integer")
        self.min_sequentiality = min_sequentiality
        self.prefetch_every = prefetch_every
        self._decisions = 0

    def decide(self, snapshot: Mapping[str, Any]) -> PolicyDecision:
        self._decisions += 1
        state = snapshot.get("rl_state", snapshot)
        candidates: Sequence[Mapping[str, Any]] = snapshot.get("candidates", ())
        sequentiality = float(state.get("sequentiality", 0.0))
        if (
            sequentiality >= self.min_sequentiality
            and candidates
            and (self._decisions - 1) % self.prefetch_every == 0
        ):
            return PolicyDecision(candidate_action(0), "sequential_pattern")
        return PolicyDecision(0, "insufficient_sequentiality")


class AdaptiveSequentialPolicy:
    """Conservative sequential prefetcher with latency-based backoff."""

    def __init__(
        self,
        *,
        min_sequentiality: float = 0.8,
        min_confidence: float = 0.7,
        warmup_reads: int = 32,
        prefetch_every: int = 64,
        tolerance: float = 0.15,
        max_bad_reads: int = 3,
    ) -> None:
        if not 0 <= min_sequentiality <= 1 or not 0 <= min_confidence <= 1:
            raise ValueError("thresholds must be between 0 and 1")
        if (
            min(warmup_reads, prefetch_every, max_bad_reads) <= 0
            or tolerance < 0
        ):
            raise ValueError("warmup_reads, prefetch_every, and max_bad_reads must be positive")
        self.min_sequentiality = min_sequentiality
        self.min_confidence = min_confidence
        self.warmup_reads = warmup_reads
        self.prefetch_every = prefetch_every
        self.tolerance = tolerance
        self.max_bad_reads = max_bad_reads
        self._reads = 0
        self._baseline_us: float | None = None
        self._bad_reads = 0
        self._enabled = True

    def decide(self, snapshot: Mapping[str, Any]) -> PolicyDecision:
        self._reads += 1
        if not self._enabled or self._reads <= self.warmup_reads:
            return PolicyDecision(0, "adaptive_warmup_or_backoff")
        state = snapshot.get("rl_state", snapshot)
        candidates: Sequence[Mapping[str, Any]] = snapshot.get("candidates", ())
        sequentiality = float(state.get("sequentiality", 0.0))
        if (
            candidates
            and sequentiality >= self.min_sequentiality
            and float(candidates[0].get("confidence", 0.0)) >= self.min_confidence
            and (self._reads - self.warmup_reads - 1) % self.prefetch_every == 0
        ):
            return PolicyDecision(candidate_action(0), "adaptive_sequential_pattern")
        return PolicyDecision(0, "adaptive_gate")

    def observe_outcome(self, action: int, latency_us: float) -> None:
        """Update the controller after each demand read."""
        latency = max(0.0, float(latency_us))
        if action == 0 and self._reads <= self.warmup_reads:
            self._baseline_us = (
                latency
                if self._baseline_us is None
                else 0.9 * self._baseline_us + 0.1 * latency
            )
        elif action > 0 and self._baseline_us is not None:
            if latency > self._baseline_us * (1.0 + self.tolerance):
                self._bad_reads += 1
                if self._bad_reads >= self.max_bad_reads:
                    self._enabled = False
            else:
                self._bad_reads = 0
