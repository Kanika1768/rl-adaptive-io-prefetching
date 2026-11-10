"""Train and save a Q-learning checkpoint from replay transitions.

Each JSONL line must contain ``snapshot``, ``action`` and ``reward``. An
optional ``next_snapshot`` supplies the bootstrap state.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

from rl.agent import QLearningAgent


def train_transitions(
    transitions: list[dict[str, Any]],
    *,
    checkpoint_path: str | Path,
    episodes: int = 1,
    seed: int = 0,
) -> QLearningAgent:
    if not transitions:
        raise ValueError("at least one transition is required")
    agent = QLearningAgent(seed=seed)
    for _ in range(episodes):
        for transition in transitions:
            agent.update(
                transition["snapshot"],
                transition["action"],
                transition["reward"],
                transition.get("next_snapshot"),
            )
    agent.save(checkpoint_path)
    return agent


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("transitions", type=Path)
    parser.add_argument("--checkpoint", type=Path, required=True)
    parser.add_argument("--episodes", type=int, default=1)
    parser.add_argument("--seed", type=int, default=0)
    args = parser.parse_args()
    transitions = [
        json.loads(line)
        for line in args.transitions.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    train_transitions(
        transitions,
        checkpoint_path=args.checkpoint,
        episodes=args.episodes,
        seed=args.seed,
    )


if __name__ == "__main__":
    main()
