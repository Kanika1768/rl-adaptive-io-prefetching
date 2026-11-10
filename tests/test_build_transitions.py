import json

from rl.build_transitions import build_transitions


def test_build_transitions_uses_measured_latency(tmp_path):
    source = tmp_path / "online.jsonl"
    source.write_text(json.dumps({
        "snapshot": {
            "rl_state": {"state_vector": [0.0]},
            "candidates": [],
        },
        "action": 0,
        "demand_latency_us": 20,
        "prefetch_status": "NO_PREFETCH",
    }) + "\n", encoding="utf-8")
    destination = tmp_path / "transitions.jsonl"
    assert build_transitions(source, destination) == 1
    transition = json.loads(destination.read_text())
    assert transition["reward"] == -0.2
