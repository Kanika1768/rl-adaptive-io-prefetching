from rl import (
    NoPrefetchPolicy,
    AdaptiveSequentialPolicy,
    QLearningAgent,
    SequentialPolicy,
    calculate_reward,
    decision_to_action,
    ReplayEnvironment,
)
from rl.train import train_transitions


def snapshot(sequentiality=1.0):
    return {
        "rl_state": {"sequentiality": sequentiality, "state_vector": [sequentiality] * 11},
        "candidates": [
            {
                "file_id": "file-a",
                "offset_bytes": 4096,
                "length_bytes": 4096,
                "confidence": 0.9,
            }
        ],
    }


def test_baselines_and_candidate_conversion():
    current = snapshot()
    assert NoPrefetchPolicy().decide(current).action == 0
    decision = SequentialPolicy().decide(current)
    assert decision.action == 1
    action = decision_to_action(decision, current["candidates"], request_id="r1")
    assert action.file_id == "file-a"
    assert action.request_id == "r1"


def test_sequential_policy_can_throttle_prefetches():
    policy = SequentialPolicy(prefetch_every=2)
    current = snapshot()
    assert policy.decide(current).action == 1
    assert policy.decide(current).action == 0


def test_adaptive_policy_warms_up_and_backs_off():
    policy = AdaptiveSequentialPolicy(warmup_reads=2, prefetch_every=1, max_bad_reads=2)
    current = snapshot()
    assert policy.decide(current).action == 0
    policy.observe_outcome(0, 10)
    assert policy.decide(current).action == 0
    policy.observe_outcome(0, 10)
    assert policy.decide(current).action == 1
    policy.observe_outcome(1, 100)
    assert policy.decide(current).action == 1
    policy.observe_outcome(1, 100)
    assert policy.decide(current).action == 0


def test_q_learning_update_is_reproducible_and_selects_rewarded_action():
    current = snapshot()
    agent = QLearningAgent(epsilon=0, seed=7)
    agent.update(current, 1, 4.0)
    assert agent.choose_action(current, explore=False).action == 1
    assert agent.q_value(current, 1) == 0.4


def test_replay_training_returns_episode_rewards():
    current = snapshot()
    environment = ReplayEnvironment([current], lambda _snapshot, action: 2.0 if action == 1 else 0.0)
    agent = QLearningAgent(epsilon=0, seed=3)
    assert agent.train(environment, episodes=2) == [0.0, 0.0]
    agent.epsilon = 1
    assert agent.train(environment, episodes=1) == [2.0]


def test_reward_requires_outcome_evidence_for_usefulness():
    assert calculate_reward({"status": "SUBMITTED", "length_bytes": 4096}) == 0
    assert calculate_reward(
        {"status": "SUBMITTED", "useful_bytes": 4096, "wasted_bytes": 1024}
    ) == 3840
    assert calculate_reward({"status": "REJECTED"}) == -1


def test_checkpoint_round_trip_and_transition_training(tmp_path):
    current = snapshot()
    checkpoint = tmp_path / "policy.json"
    train_transitions(
        [{"snapshot": current, "action": 1, "reward": 3.0}],
        checkpoint_path=checkpoint,
    )
    loaded = QLearningAgent.load(checkpoint)
    assert loaded.choose_action(current, explore=False).action == 1
