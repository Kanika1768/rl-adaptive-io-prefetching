"""Deterministic tests for Person 2 feature engineering and prediction."""

import pytest

from features import (
    EventValidationError,
    FeatureExtractor,
    normalize_event,
)
from features.synthetic import generate_synthetic_trace


PAGE = 4096


def file_events(offsets, *, start_ns=1_000_000_000, interval_ns=1_000_000,
                file_id="file-A", size=PAGE):
    events = []
    for index, offset in enumerate(offsets):
        events.append({
            "schema_version": 1,
            "timestamp_ns": start_ns + index * interval_ns,
            "event": "block_rq_issue",
            "operation": "READ",
            "device": "8:0",
            "block_address": offset // 512,
            "size_bytes": size,
            "file_id": file_id,
            "file_offset": offset,
            "sequence": index,
        })
    return events


def test_normalize_collector_event_uses_file_byte_offset():
    access = normalize_event(file_events([8192])[0])
    assert access is not None
    assert access.stream_id == "file:file-A"
    assert access.address_bytes == 8192
    assert access.block_address_sectors == 16


def test_normalize_block_address_uses_512_byte_sectors():
    event = {
        "timestamp": 2.0,
        "event": "block_rq_issue",
        "operation": "READ",
        "device_major": 8,
        "device_minor": 16,
        "sector": 12,
        "nr_sectors": 8,
    }
    access = normalize_event(event)
    assert access.address_bytes == 12 * 512
    assert access.size_bytes == 8 * 512
    assert access.stream_id == "device:8:16"


def test_completion_bio_queue_and_write_events_are_not_double_counted():
    base = file_events([0])[0]
    completion = {**base, "event": "block_rq_complete"}
    bio = {**base, "event": "block_bio_queue"}
    write = {**base, "operation": "WRITE", "rwbs": "W"}
    extractor = FeatureExtractor()
    assert extractor.observe(completion) is None
    assert extractor.observe(bio) is None
    assert extractor.observe(write) is None
    assert extractor.observe(base) is not None


def test_malformed_selected_read_event_raises_clear_error():
    event = {"event": "block_rq_issue", "operation": "READ", "timestamp_ns": 1, "size_bytes": PAGE}
    with pytest.raises(EventValidationError, match="needs file_id"):
        normalize_event(event)


def test_sequential_workload_has_full_sequentiality_and_forward_candidates():
    events = file_events([0, PAGE, 2 * PAGE, 3 * PAGE, 4 * PAGE])
    snapshots = FeatureExtractor().extract(events)
    final = snapshots[-1]
    assert final.features["sequentiality"] == 1.0
    assert final.features["sequential_run_length"] == 4
    assert final.candidates
    assert final.candidates[0]["offset_bytes"] == 5 * PAGE
    assert final.candidates[0]["reason"] == "sequential_pattern"
    assert all(0.0 <= item["confidence"] <= 1.0 for item in final.candidates)


def test_random_workload_does_not_claim_sequentiality():
    events = generate_synthetic_trace("random", num_events=80, seed=19)
    snapshots = FeatureExtractor().extract(events)
    sequentialities = [item.features["sequentiality"] for item in snapshots[3:]]
    assert max(sequentialities) < 0.5
    assert snapshots[-1].features["recent_read_frequency"] <= 80


def test_repeated_pattern_reports_reuse_and_transition_candidate():
    # A, B, C, B, C, B: after the final B, B -> C is a learned transition.
    offsets = [0, PAGE, 2 * PAGE, PAGE, 2 * PAGE, PAGE]
    final = FeatureExtractor().extract(file_events(offsets))[-1]
    assert final.features["reuse_distance_pages"] is not None
    assert final.features["reuse_distance_pages"] >= 1
    assert final.features["current_page_frequency"] == 3
    assert final.features["recency_ms"] == 2.0
    assert any(
        item["reason"] == "repeated_transition" and item["offset_bytes"] == 2 * PAGE
        for item in final.candidates
    )


def test_interarrival_and_working_set_are_calculated_in_documented_units():
    events = file_events([0, PAGE, 2 * PAGE], interval_ns=2_000_000)
    final = FeatureExtractor().extract(events)[-1]
    assert final.features["interarrival_ms"] == 2.0
    assert final.features["mean_interarrival_ms"] == 2.0
    assert final.features["working_set_pages"] == 3
    assert final.features["estimated_working_set_bytes"] == 3 * PAGE


def test_history_window_prunes_old_accesses():
    events = file_events(
        [0, PAGE, 2 * PAGE],
        start_ns=1_000_000_000,
        interval_ns=2_000_000_000,
    )
    snapshots = FeatureExtractor(history_window_seconds=1.0).extract(events)
    assert [item.features["recent_read_frequency"] for item in snapshots] == [1, 1, 1]
    assert snapshots[-1].features["working_set_pages"] == 1


def test_block_only_trace_emits_non_executable_predictions_not_file_candidates():
    events = generate_synthetic_trace("sequential", num_events=5, file_id=None)
    final = FeatureExtractor().extract(events)[-1]
    assert final.candidates == ()
    assert final.block_predictions
    assert all(item["executable"] is False for item in final.block_predictions)
    assert all("file_id" not in item for item in final.block_predictions)


def test_file_size_boundaries_clip_candidates_and_drop_out_of_bounds_ranges():
    events = file_events([0, PAGE, 2 * PAGE])
    final = FeatureExtractor(file_sizes={"file-A": 3 * PAGE + 1024}).extract(events)[-1]
    assert final.candidates
    assert all(item["offset_bytes"] + item["length_bytes"] <= 3 * PAGE + 1024
               for item in final.candidates)
    assert all(item["length_bytes"] > 0 for item in final.candidates)


def test_rl_state_has_fixed_normalized_vector_and_explicit_missing_masks():
    first = FeatureExtractor().extract(file_events([0]))[0]
    state = first.rl_state
    assert state["state_vector_order"] == [
        "sequentiality", "read_frequency", "page_frequency", "recency", "reuse_distance",
        "interarrival", "working_set", "candidate_count", "recency_missing",
        "reuse_distance_missing", "interarrival_missing",
    ]
    assert len(state["state_vector"]) == len(state["state_vector_order"])
    assert all(0.0 <= value <= 1.0 for value in state["state_vector"])
    assert state["recency_ms"] is None
    assert state["reuse_distance_pages"] is None
    assert state["normalized"]["recency_missing"] == 1.0
    assert state["normalized"]["reuse_distance_missing"] == 1.0


def test_identical_trace_replay_is_deterministic():
    events = generate_synthetic_trace("mixed", num_events=40, seed=123)
    one = [item.to_dict() for item in FeatureExtractor().extract(events)]
    two = [item.to_dict() for item in FeatureExtractor().extract(events)]
    assert one == two


def test_extract_sorts_events_by_timestamp_and_streams_remain_isolated():
    events = file_events([0, PAGE, 2 * PAGE])
    events.reverse()
    snapshots = FeatureExtractor().extract(events)
    assert [item.timestamp_ns for item in snapshots] == sorted(
        item.timestamp_ns for item in snapshots
    )

    mixed_devices = []
    for device, base in [("8:0", 0), ("8:16", 500)]:
        for index in range(3):
            mixed_devices.append({
                "timestamp_ns": 1_000_000_000 + index * 1_000_000,
                "event": "block_rq_issue",
                "operation": "READ",
                "device": device,
                "block_address": base + index * 8,
                "size_bytes": PAGE,
            })
    by_device = FeatureExtractor().extract(mixed_devices)
    assert {item.stream_id for item in by_device} == {"device:8:0", "device:8:16"}


def test_out_of_order_streaming_event_is_rejected():
    extractor = FeatureExtractor()
    first, second = file_events([0, PAGE])
    extractor.observe(second)
    with pytest.raises(ValueError, match="chronological"):
        extractor.observe(first)


def test_synthetic_generator_is_seeded_and_workload_shapes_differ():
    a = generate_synthetic_trace("random", num_events=20, seed=5)
    b = generate_synthetic_trace("random", num_events=20, seed=5)
    c = generate_synthetic_trace("random", num_events=20, seed=6)
    assert a == b
    assert [e["file_offset"] for e in a] != [e["file_offset"] for e in c]
    assert generate_synthetic_trace("sequential", num_events=4)[-1]["file_offset"] == 3 * PAGE


def test_candidate_schema_matches_person3_executor_handoff():
    final = FeatureExtractor().extract(file_events([0, PAGE, 2 * PAGE]))[-1]
    for candidate in final.candidates:
        assert set(("file_id", "offset_bytes", "length_bytes", "confidence", "reason")) <= set(candidate)
        assert candidate["file_id"] == "file-A"
        assert candidate["offset_bytes"] >= 0
        assert candidate["length_bytes"] > 0



def test_trace_replay_writes_jsonl_snapshots(tmp_path):
    source = tmp_path / "input.jsonl"
    output = tmp_path / "out" / "features.jsonl"
    events = file_events([0, PAGE, 2 * PAGE])
    source.write_text("".join(__import__("json").dumps(item) + "\n" for item in events))

    snapshots = FeatureExtractor().replay_jsonl(source, output_path=output)
    lines = output.read_text().splitlines()
    assert len(snapshots) == 3
    assert len(lines) == 3
    assert __import__("json").loads(lines[-1])["rl_state"]["candidate_count"] >= 1


def test_no_candidate_is_emitted_for_range_overlapping_current_read():
    events = file_events([PAGE, PAGE])
    final = FeatureExtractor().extract(events)[-1]
    assert all(
        not (
            candidate["offset_bytes"] < PAGE * 2
            and candidate["offset_bytes"] + candidate["length_bytes"] > PAGE
        )
        for candidate in final.candidates
    )
