"""A small reproducible tabular Q-learning policy."""

from __future__ import annotations

import random
import json
from collections import defaultdict
from pathlib import Path
from typing import Any, Mapping, Sequence

from rl.policy import PolicyDecision


class QLearningAgent:
    """Tabular Q-learning over discretized feature state vectors.

    Action zero is NO_PREFETCH; actions 1..N select ranked candidates.
    """

    def __init__(
        self,
        *,
        learning_rate: float = 0.1,
        discount_factor: float = 0.9,
        epsilon: float = 0.1,
        state_bins: int = 8,
        seed: int = 0,
    ) -> None:
        if not 0 < learning_rate <= 1 or not 0 <= discount_factor <= 1:
            raise ValueError("learning_rate and discount_factor must be in valid ranges")
        if not 0 <= epsilon <= 1 or isinstance(state_bins, bool) or state_bins < 2:
            raise ValueError("epsilon must be in [0, 1] and state_bins must be at least 2")
        self.learning_rate = learning_rate
        self.discount_factor = discount_factor
        self.epsilon = epsilon
        self.state_bins = state_bins
        self._random = random.Random(seed)
        self._q: defaultdict[tuple[int, ...], dict[int, float]] = defaultdict(dict)

    def state_key(self, snapshot: Mapping[str, Any]) -> tuple[int, ...]:
        state = snapshot.get("rl_state", snapshot)
        vector = state.get("state_vector")
        if not isinstance(vector, Sequence) or isinstance(vector, (str, bytes)):
            raise ValueError("snapshot must contain rl_state.state_vector")
        return tuple(
            max(0, min(self.state_bins - 1, int(float(value) * self.state_bins)))
            for value in vector
        )

    def choose_action(self, snapshot: Mapping[str, Any], *, explore: bool = True) -> PolicyDecision:
        candidates = snapshot.get("candidates", ())
        action_count = len(candidates) + 1
        state = self.state_key(snapshot)
        if explore and self._random.random() < self.epsilon:
            action = self._random.randrange(action_count)
        else:
            values = [self._q[state].get(index, 0.0) for index in range(action_count)]
            best = max(values)
            action = values.index(best)
        return PolicyDecision(action, "q_learning")

    def update(
        self,
        snapshot: Mapping[str, Any],
        action: int,
        reward: float,
        next_snapshot: Mapping[str, Any] | None = None,
    ) -> None:
        if isinstance(action, bool) or not isinstance(action, int) or action < 0:
            raise ValueError("action must be a non-negative integer")
        state = self.state_key(snapshot)
        if action > len(snapshot.get("candidates", ())) :
            raise ValueError("action does not refer to an available candidate")
        old = self._q[state].get(action, 0.0)
        future = 0.0
        if next_snapshot is not None:
            next_state = self.state_key(next_snapshot)
            future = max(self._q[next_state].values(), default=0.0)
        self._q[state][action] = old + self.learning_rate * (
            float(reward) + self.discount_factor * future - old
        )

    def q_value(self, snapshot: Mapping[str, Any], action: int) -> float:
        return self._q[self.state_key(snapshot)].get(action, 0.0)

    def save(self, path: str | Path) -> None:
        """Persist the learned table and hyperparameters as portable JSON."""
        destination = Path(path)
        destination.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "schema_version": 1,
            "learning_rate": self.learning_rate,
            "discount_factor": self.discount_factor,
            "epsilon": self.epsilon,
            "state_bins": self.state_bins,
            "q_table": [
                {"state": list(state), "values": values}
                for state, values in self._q.items()
            ],
        }
        destination.write_text(json.dumps(payload, sort_keys=True), encoding="utf-8")

    @classmethod
    def load(cls, path: str | Path, *, seed: int = 0) -> "QLearningAgent":
        """Load a checkpoint written by :meth:`save`."""
        source = Path(path)
        try:
            payload = json.loads(source.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as error:
            raise ValueError(f"Unable to read RL checkpoint {source}") from error
        if payload.get("schema_version") != 1 or not isinstance(payload.get("q_table"), list):
            raise ValueError("Unsupported or malformed RL checkpoint")
        agent = cls(
            learning_rate=payload["learning_rate"],
            discount_factor=payload["discount_factor"],
            epsilon=payload["epsilon"],
            state_bins=payload["state_bins"],
            seed=seed,
        )
        for item in payload["q_table"]:
            state = tuple(int(value) for value in item["state"])
            agent._q[state] = {int(action): float(value) for action, value in item["values"].items()}
        return agent

    def train(self, environment: Any, *, episodes: int = 1) -> list[float]:
        """Train on a replay environment and return total reward per episode."""
        if isinstance(episodes, bool) or not isinstance(episodes, int) or episodes <= 0:
            raise ValueError("episodes must be a positive integer")
        totals: list[float] = []
        for _ in range(episodes):
            current = environment.reset()
            total = 0.0
            while current is not None:
                decision = self.choose_action(current, explore=True)
                next_snapshot, reward, done = environment.step(decision.action)
                self.update(current, decision.action, reward, next_snapshot)
                total += reward
                current = None if done else next_snapshot
            totals.append(total)
        return totals
