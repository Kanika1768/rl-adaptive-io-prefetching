"""Replay environment for deterministic offline policy training and evaluation."""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from typing import Any


class ReplayEnvironment:
    """Iterate feature snapshots and apply a caller-provided reward function."""

    def __init__(
        self,
        snapshots: Iterable[Mapping[str, Any]],
        reward_for: Callable[[Mapping[str, Any], int], float],
    ) -> None:
        self._snapshots = tuple(snapshots)
        self._reward_for = reward_for
        self._position = 0

    def reset(self) -> Mapping[str, Any] | None:
        self._position = 0
        return self._snapshots[0] if self._snapshots else None

    def step(self, action: int) -> tuple[Mapping[str, Any] | None, float, bool]:
        if not self._snapshots or self._position >= len(self._snapshots):
            raise RuntimeError("replay is exhausted; call reset()")
        snapshot = self._snapshots[self._position]
        reward = float(self._reward_for(snapshot, action))
        self._position += 1
        done = self._position == len(self._snapshots)
        next_snapshot = None if done else self._snapshots[self._position]
        return next_snapshot, reward, done

    def __len__(self) -> int:
        return len(self._snapshots)
