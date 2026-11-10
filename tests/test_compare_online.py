import json

from integration.compare_online import main


def test_comparison_rejects_nonpositive_repetitions(monkeypatch):
    monkeypatch.setattr("sys.argv", ["compare_online", "file", "--repetitions", "0"])
    try:
        main()
    except SystemExit as error:
        assert error.code == 2


def test_online_result_contains_comparison_fields(tmp_path):
    from integration.online_experiment import run_online_experiment

    source = tmp_path / "workload.bin"
    source.write_bytes(b"x" * 8192)
    result = run_online_experiment(
        source,
        pattern="sequential",
        policy="no_prefetch",
        output_path=tmp_path / "run.jsonl",
        prefetch_log_path=tmp_path / "prefetch.jsonl",
    )
    assert result["wall_time_us"] >= result["average_demand_latency_us"]
    assert result["median_demand_latency_us"] >= 0
