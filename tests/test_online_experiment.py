import json

from integration.online_experiment import run_online_experiment


def test_online_experiment_orders_decision_before_real_read(tmp_path):
    source = tmp_path / "workload.bin"
    source.write_bytes(b"x" * (4096 * 4))
    output = tmp_path / "online.jsonl"
    prefetch = tmp_path / "prefetch.jsonl"

    result = run_online_experiment(
        source,
        pattern="sequential",
        policy="heuristic",
        output_path=output,
        prefetch_log_path=prefetch,
        prefetch_every=1,
    )

    assert result["read_count"] == 4
    records = [json.loads(line) for line in output.read_text().splitlines()]
    assert records[0]["action"] == 0
    assert any(record["action"] == 1 for record in records)
    assert all(record["read_bytes"] == 4096 for record in records)
    assert len(records[0]["snapshot"]["rl_state"]["state_vector"]) == 11


def test_online_rate_limit_applies_to_rl_policy(tmp_path):
    source = tmp_path / "workload.bin"
    source.write_bytes(b"x" * (4096 * 8))
    result = run_online_experiment(
        source,
        pattern="sequential",
        policy="rl",
        output_path=tmp_path / "online.jsonl",
        prefetch_log_path=tmp_path / "prefetch.jsonl",
        prefetch_every=4,
    )
    assert result["prefetch_decisions"] <= 2
    assert result["cache_reset_requested"] is True
    assert result["prefetch_budget_bytes"] == 32 * 1024 * 1024
