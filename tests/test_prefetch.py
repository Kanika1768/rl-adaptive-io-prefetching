"""Tests for the Safe Prefetch Executor (Person 4).

Covers registry management, file descriptor tracking, identity verification,
descriptor reuse protection, safe error handling, and request validation.
"""

import json
import os
import tempfile
import threading
import warnings
from pathlib import Path

import pytest

from prefetch.registry import (
    DuplicateFileError,
    FileIdentityError,
    FileNotFoundInRegistryError,
    FileRegistry,
    InvalidFileError,
    RegisteredFile,
    RegistryError,
)
from prefetch.validator import (
    DEFAULT_MAX_REQUEST_BYTES,
    ExceededMaxRequestSizeError,
    InvalidActionTypeError,
    InvalidRangeError,
    PrefetchAction,
    RequestValidator,
    UnregisteredFileValidationError,
    ValidationError,
)


def _create_temp_file(tmp_path: Path, name: str = "test_file.bin", size: int = 1024) -> Path:
    file_path = tmp_path / name
    file_path.write_bytes(b"A" * size)
    return file_path


def test_register_valid_file(tmp_path):
    registry = FileRegistry()
    test_path = _create_temp_file(tmp_path, "file1.bin", 2048)

    entry = registry.register("file_1", test_path)

    assert isinstance(entry, RegisteredFile)
    assert entry.file_id == "file_1"
    assert entry.path == test_path.resolve()
    assert entry.file_size == 2048
    assert entry.fd > 0
    assert entry.device_id > 0
    assert entry.inode > 0

    assert "file_1" in registry
    assert len(registry) == 1
    assert registry.list_files() == ["file_1"]
    assert registry.get("file_1") == entry

    registry.close()


def test_register_duplicate_file_id_fails(tmp_path):
    registry = FileRegistry()
    path1 = _create_temp_file(tmp_path, "f1.bin", 512)
    path2 = _create_temp_file(tmp_path, "f2.bin", 1024)

    registry.register("f_dup", path1)
    with pytest.raises(DuplicateFileError, match="already registered"):
        registry.register("f_dup", path2)

    registry.close()


def test_register_invalid_file_id():
    registry = FileRegistry()
    with pytest.raises(ValueError, match="non-empty string"):
        registry.register("", "/tmp/somefile")
    with pytest.raises(ValueError, match="non-empty string"):
        registry.register("   ", "/tmp/somefile")
    with pytest.raises(ValueError, match="non-empty string"):
        registry.register(None, "/tmp/somefile")  # type: ignore
    registry.close()


def test_register_nonexistent_file(tmp_path):
    registry = FileRegistry()
    nonexistent = tmp_path / "does_not_exist.bin"

    with pytest.raises(InvalidFileError, match="Cannot open file"):
        registry.register("bad_file", nonexistent)

    assert "bad_file" not in registry
    assert len(registry) == 0
    registry.close()


def test_register_directory_rejected(tmp_path):
    registry = FileRegistry()
    sub_dir = tmp_path / "subdir"
    sub_dir.mkdir()

    with pytest.raises(InvalidFileError, match="not a regular file"):
        registry.register("dir_id", sub_dir)

    assert "dir_id" not in registry
    registry.close()


def test_get_unregistered_file_raises():
    registry = FileRegistry()
    with pytest.raises(FileNotFoundInRegistryError, match="not registered"):
        registry.get("unknown_id")
    registry.close()


def test_verify_file_success(tmp_path):
    registry = FileRegistry()
    test_path = _create_temp_file(tmp_path, "verify.bin", 4096)
    entry = registry.register("v_id", test_path)

    verified = registry.verify_file("v_id")
    assert verified == entry
    registry.close()


def test_verify_unregistered_file_raises():
    registry = FileRegistry()
    with pytest.raises(FileNotFoundInRegistryError, match="not registered"):
        registry.verify_file("missing_id")
    registry.close()


def test_verify_detects_closed_descriptor(tmp_path):
    registry = FileRegistry()
    test_path = _create_temp_file(tmp_path, "closed.bin", 512)
    entry = registry.register("c_id", test_path)

    # Externally close descriptor to simulate corrupted or closed fd
    os.close(entry.fd)

    with pytest.raises(InvalidFileError, match="invalid or closed"):
        registry.verify_file("c_id")

    registry.close()


def test_verify_detects_size_change(tmp_path):
    registry = FileRegistry()
    test_path = _create_temp_file(tmp_path, "size_change.bin", 1024)
    registry.register("size_id", test_path)

    # Mutate file size on disk while open
    with open(test_path, "ab") as f:
        f.write(b"extra_bytes")

    with pytest.raises(FileIdentityError, match="File size mismatch"):
        registry.verify_file("size_id")

    registry.close()


def test_unregister_closes_descriptor(tmp_path):
    registry = FileRegistry()
    test_path = _create_temp_file(tmp_path, "unreg.bin", 1024)
    entry = registry.register("unreg_id", test_path)
    fd = entry.fd

    # Descriptor should be valid
    os.fstat(fd)

    registry.unregister("unreg_id")
    assert "unreg_id" not in registry

    # Descriptor should now be closed; fstat should raise EBADF
    with pytest.raises(OSError):
        os.fstat(fd)

    registry.close()


def test_unregister_nonexistent_raises():
    registry = FileRegistry()
    with pytest.raises(FileNotFoundInRegistryError, match="not found"):
        registry.unregister("ghost_id")
    registry.close()


def test_context_manager_and_close_cleanup(tmp_path):
    test_path1 = _create_temp_file(tmp_path, "cm1.bin", 512)
    test_path2 = _create_temp_file(tmp_path, "cm2.bin", 512)

    with FileRegistry() as registry:
        e1 = registry.register("cm1", test_path1)
        e2 = registry.register("cm2", test_path2)
        fd1, fd2 = e1.fd, e2.fd
        # Confirm open
        os.fstat(fd1)
        os.fstat(fd2)

    # After with-block, all descriptors must be closed
    with pytest.raises(OSError):
        os.fstat(fd1)
    with pytest.raises(OSError):
        os.fstat(fd2)


def test_thread_safe_concurrent_access(tmp_path):
    registry = FileRegistry()
    paths = [_create_temp_file(tmp_path, f"thr_{i}.bin", 512) for i in range(10)]
    errors = []

    def worker(idx: int):
        try:
            file_id = f"f_{idx}"
            registry.register(file_id, paths[idx])
            registry.verify_file(file_id)
            entry = registry.get(file_id)
            assert entry.file_size == 512
        except Exception as ex:
            errors.append(ex)

    threads = [threading.Thread(target=worker, args=(i,)) for i in range(10)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert len(errors) == 0
    assert len(registry) == 10
    registry.close()


def test_unregister_protects_against_reused_file_descriptor(tmp_path):
    """If a registered fd is closed externally and reused for an unrelated file,

    unregister() must verify device and inode and NOT close the unrelated fd.
    """
    path_a = _create_temp_file(tmp_path, "file_a.bin", 512)
    path_b = _create_temp_file(tmp_path, "file_b.bin", 1024)

    registry = FileRegistry()
    entry_a = registry.register("file_a", path_a)
    registered_fd = entry_a.fd

    # Externally close registered_fd (simulating a bug or external library close)
    os.close(registered_fd)

    # Immediately open unrelated file B. POSIX allocates lowest free fd, reusing registered_fd!
    unrelated_fd = os.open(path_b, os.O_RDONLY)
    assert unrelated_fd == registered_fd, "POSIX did not reuse lowest descriptor"

    try:
        # Unregistering file_a must NOT close unrelated_fd
        registry.unregister("file_a")

        # Verify unrelated_fd is STILL VALID and open
        st_b = os.fstat(unrelated_fd)
        assert st_b.st_size == 1024
        # Reading from unrelated_fd should succeed
        data = os.read(unrelated_fd, 4)
        assert data == b"AAAA"
    finally:
        os.close(unrelated_fd)
        registry.close()


def test_close_protects_against_reused_file_descriptor(tmp_path):
    """If a registered fd is closed externally and reused for an unrelated file,

    close() must NOT close the unrelated fd.
    """
    path_a = _create_temp_file(tmp_path, "close_a.bin", 512)
    path_b = _create_temp_file(tmp_path, "close_b.bin", 1024)

    registry = FileRegistry()
    entry_a = registry.register("file_a", path_a)
    registered_fd = entry_a.fd

    # Externally close registered_fd
    os.close(registered_fd)

    # Open unrelated file B, reusing registered_fd
    unrelated_fd = os.open(path_b, os.O_RDONLY)
    assert unrelated_fd == registered_fd

    try:
        # close() must NOT close unrelated_fd
        registry.close()

        # unrelated_fd must still be valid and open
        st_b = os.fstat(unrelated_fd)
        assert st_b.st_size == 1024
    finally:
        os.close(unrelated_fd)


def test_unregister_and_close_handle_already_closed_descriptor(tmp_path):
    """If an fd was closed externally without reuse, unregister and close should not raise."""
    path_a = _create_temp_file(tmp_path, "ebadf_a.bin", 512)
    path_b = _create_temp_file(tmp_path, "ebadf_b.bin", 512)

    registry = FileRegistry()
    entry_a = registry.register("file_a", path_a)
    entry_b = registry.register("file_b", path_b)

    # Externally close both without opening new files
    os.close(entry_a.fd)
    os.close(entry_b.fd)

    # unregister should succeed without EBADF
    registry.unregister("file_a")

    # close should succeed without EBADF
    registry.close()
    assert registry.is_closed


def test_registry_closed_state_guards(tmp_path):
    """Operations on a closed registry must be safely rejected."""
    path_a = _create_temp_file(tmp_path, "guard.bin", 512)
    registry = FileRegistry()
    registry.register("f1", path_a)
    registry.close()

    assert registry.is_closed
    assert registry.list_files() == []
    assert "f1" not in registry

    with pytest.raises(RegistryError, match="FileRegistry is closed"):
        registry.register("f2", path_a)

    with pytest.raises(RegistryError, match="FileRegistry is closed"):
        registry.get("f1")

    with pytest.raises(RegistryError, match="FileRegistry is closed"):
        registry.verify_file("f1")

    with pytest.raises(RegistryError, match="FileRegistry is closed"):
        registry.unregister("f1")

    # Calling close() again must be safe idempotent no-op
    registry.close()
    assert registry.is_closed


def test_destructor_does_not_close_descriptors_and_warns(tmp_path):
    """FileRegistry.__del__ must not perform resource cleanup and must warn if unclosed."""
    path_a = _create_temp_file(tmp_path, "destructor.bin", 512)
    reg = FileRegistry()
    entry = reg.register("d_file", path_a)
    fd = entry.fd

    with pytest.warns(ResourceWarning, match="FileRegistry does not perform resource cleanup"):
        reg.__del__()

    # Descriptors must NOT have been closed by __del__
    st = os.fstat(fd)
    assert st.st_size == 512

    # Clean up explicitly
    reg.close()


# ============================================================================
# Validator Tests (Checkpoint 2)
# ============================================================================


def test_validator_valid_action(tmp_path):
    registry = FileRegistry()
    path = _create_temp_file(tmp_path, "valid.bin", 8192)
    entry = registry.register("valid_file", path)
    validator = RequestValidator(registry)

    action = PrefetchAction(file_id="valid_file", offset_bytes=1024, length_bytes=4096)
    result = validator.validate(action)

    assert result == entry
    assert result.fd == entry.fd
    registry.close()


def test_validator_valid_action_with_request_id(tmp_path):
    registry = FileRegistry()
    path = _create_temp_file(tmp_path, "valid_req.bin", 4096)
    registry.register("valid_req", path)
    validator = RequestValidator(registry)

    action = PrefetchAction(
        file_id="valid_req",
        offset_bytes=0,
        length_bytes=2048,
        request_id="req-12345",
    )
    result = validator.validate(action)
    assert result.file_id == "valid_req"
    registry.close()


def test_validator_exact_file_boundaries(tmp_path):
    registry = FileRegistry()
    path = _create_temp_file(tmp_path, "boundary.bin", 4096)
    registry.register("bound_file", path)
    validator = RequestValidator(registry)

    # Exact full file prefetch
    full_action = PrefetchAction(file_id="bound_file", offset_bytes=0, length_bytes=4096)
    assert validator.validate(full_action).file_size == 4096

    # Exact final byte slice
    slice_action = PrefetchAction(file_id="bound_file", offset_bytes=4000, length_bytes=96)
    assert validator.validate(slice_action).file_size == 4096

    registry.close()


def test_validator_rejects_non_prefetch_action(tmp_path):
    registry = FileRegistry()
    validator = RequestValidator(registry)

    with pytest.raises(InvalidActionTypeError, match="Expected PrefetchAction"):
        validator.validate(None)  # type: ignore

    with pytest.raises(InvalidActionTypeError, match="Expected PrefetchAction"):
        validator.validate({"file_id": "f", "offset_bytes": 0, "length_bytes": 10})  # type: ignore

    registry.close()


def test_validator_rejects_invalid_types(tmp_path):
    registry = FileRegistry()
    path = _create_temp_file(tmp_path, "types.bin", 4096)
    registry.register("type_file", path)
    validator = RequestValidator(registry)

    # Invalid file_id: empty or non-string
    with pytest.raises(InvalidActionTypeError, match="non-empty string"):
        validator.validate(PrefetchAction(file_id="", offset_bytes=0, length_bytes=100))

    with pytest.raises(InvalidActionTypeError, match="non-empty string"):
        validator.validate(PrefetchAction(file_id=123, offset_bytes=0, length_bytes=100))  # type: ignore

    # Invalid offset: float, str, bool
    with pytest.raises(InvalidActionTypeError, match="offset_bytes must be an integer"):
        validator.validate(PrefetchAction(file_id="type_file", offset_bytes=12.5, length_bytes=100))  # type: ignore

    with pytest.raises(InvalidActionTypeError, match="offset_bytes must be an integer"):
        validator.validate(PrefetchAction(file_id="type_file", offset_bytes=True, length_bytes=100))  # type: ignore

    # Invalid length: float, str, bool
    with pytest.raises(InvalidActionTypeError, match="length_bytes must be an integer"):
        validator.validate(PrefetchAction(file_id="type_file", offset_bytes=0, length_bytes=100.5))  # type: ignore

    with pytest.raises(InvalidActionTypeError, match="length_bytes must be an integer"):
        validator.validate(PrefetchAction(file_id="type_file", offset_bytes=0, length_bytes=False))  # type: ignore

    # Invalid request_id: non-string
    with pytest.raises(InvalidActionTypeError, match="request_id must be a string"):
        validator.validate(PrefetchAction(file_id="type_file", offset_bytes=0, length_bytes=100, request_id=999))  # type: ignore

    registry.close()


def test_validator_rejects_negative_offset(tmp_path):
    registry = FileRegistry()
    path = _create_temp_file(tmp_path, "neg_off.bin", 4096)
    registry.register("neg_off", path)
    validator = RequestValidator(registry)

    with pytest.raises(InvalidRangeError, match="cannot be negative"):
        validator.validate(PrefetchAction(file_id="neg_off", offset_bytes=-1, length_bytes=100))

    registry.close()


def test_validator_rejects_zero_and_negative_length(tmp_path):
    registry = FileRegistry()
    path = _create_temp_file(tmp_path, "zero_len.bin", 4096)
    registry.register("zero_len", path)
    validator = RequestValidator(registry)

    with pytest.raises(InvalidRangeError, match="strictly positive"):
        validator.validate(PrefetchAction(file_id="zero_len", offset_bytes=0, length_bytes=0))

    with pytest.raises(InvalidRangeError, match="strictly positive"):
        validator.validate(PrefetchAction(file_id="zero_len", offset_bytes=0, length_bytes=-512))

    registry.close()


def test_validator_rejects_exceeding_max_request_bytes(tmp_path):
    registry = FileRegistry()
    # Create file slightly larger than 2 MiB
    path = _create_temp_file(tmp_path, "big.bin", DEFAULT_MAX_REQUEST_BYTES + 4096)
    registry.register("big_file", path)
    validator = RequestValidator(registry)

    # Exactly 2 MiB should be valid
    exact_action = PrefetchAction(
        file_id="big_file", offset_bytes=0, length_bytes=DEFAULT_MAX_REQUEST_BYTES
    )
    assert validator.validate(exact_action) is not None

    # 2 MiB + 1 byte should be rejected
    exceeded_action = PrefetchAction(
        file_id="big_file", offset_bytes=0, length_bytes=DEFAULT_MAX_REQUEST_BYTES + 1
    )
    with pytest.raises(ExceededMaxRequestSizeError, match="exceeds configured maximum"):
        validator.validate(exceeded_action)

    registry.close()


def test_validator_configurable_max_request_bytes(tmp_path):
    registry = FileRegistry()
    path = _create_temp_file(tmp_path, "custom_max.bin", 128 * 1024)
    registry.register("custom_max", path)

    # Configure custom max of 64 KiB
    validator = RequestValidator(registry, max_request_bytes=64 * 1024)
    assert validator.max_request_bytes == 64 * 1024

    # 64 KiB passes
    valid_action = PrefetchAction(file_id="custom_max", offset_bytes=0, length_bytes=64 * 1024)
    assert validator.validate(valid_action) is not None

    # 64 KiB + 1 byte fails
    invalid_action = PrefetchAction(
        file_id="custom_max", offset_bytes=0, length_bytes=(64 * 1024) + 1
    )
    with pytest.raises(ExceededMaxRequestSizeError, match="exceeds configured maximum"):
        validator.validate(invalid_action)

    registry.close()


def test_validator_invalid_initialization():
    registry = FileRegistry()

    with pytest.raises(TypeError, match="Expected FileRegistry"):
        RequestValidator("not_a_registry")  # type: ignore

    with pytest.raises(ValueError, match="positive integer"):
        RequestValidator(registry, max_request_bytes=0)

    with pytest.raises(ValueError, match="positive integer"):
        RequestValidator(registry, max_request_bytes=-100)

    with pytest.raises(ValueError, match="positive integer"):
        RequestValidator(registry, max_request_bytes=True)  # type: ignore

    registry.close()


def test_validator_rejects_unregistered_file():
    registry = FileRegistry()
    validator = RequestValidator(registry)

    action = PrefetchAction(file_id="ghost_file", offset_bytes=0, length_bytes=1024)
    with pytest.raises(UnregisteredFileValidationError, match="not registered"):
        validator.validate(action)

    registry.close()


def test_validator_rejects_range_exceeding_file_size(tmp_path):
    registry = FileRegistry()
    path = _create_temp_file(tmp_path, "small.bin", 1024)
    registry.register("small_file", path)
    validator = RequestValidator(registry)

    # Offset 0 with length 1025 (exceeds 1024)
    with pytest.raises(InvalidRangeError, match="exceeds registered file size"):
        validator.validate(PrefetchAction(file_id="small_file", offset_bytes=0, length_bytes=1025))

    # Offset 500 with length 600 (500 + 600 = 1100 > 1024)
    with pytest.raises(InvalidRangeError, match="exceeds registered file size"):
        validator.validate(PrefetchAction(file_id="small_file", offset_bytes=500, length_bytes=600))

    # Offset at or beyond file size
    with pytest.raises(InvalidRangeError, match="exceeds registered file size"):
        validator.validate(PrefetchAction(file_id="small_file", offset_bytes=1024, length_bytes=1))

    with pytest.raises(InvalidRangeError, match="exceeds registered file size"):
        validator.validate(PrefetchAction(file_id="small_file", offset_bytes=2048, length_bytes=100))

    registry.close()


def test_validator_rejects_empty_file(tmp_path):
    registry = FileRegistry()
    path = _create_temp_file(tmp_path, "empty.bin", 0)
    registry.register("empty_file", path)
    validator = RequestValidator(registry)

    with pytest.raises(InvalidRangeError, match="exceeds registered file size"):
        validator.validate(PrefetchAction(file_id="empty_file", offset_bytes=0, length_bytes=1))

    registry.close()


def test_validator_detects_closed_descriptor(tmp_path):
    registry = FileRegistry()
    path = _create_temp_file(tmp_path, "closed_v.bin", 4096)
    entry = registry.register("closed_v", path)
    validator = RequestValidator(registry)

    action = PrefetchAction(file_id="closed_v", offset_bytes=0, length_bytes=1024)

    # Validate works initially
    assert validator.validate(action) == entry

    # Externally close descriptor
    os.close(entry.fd)

    # Validator must reject because descriptor identity verification fails
    with pytest.raises(ValidationError, match="identity verification failed"):
        validator.validate(action)

    registry.close()


def test_validator_detects_file_size_tampering(tmp_path):
    registry = FileRegistry()
    path = _create_temp_file(tmp_path, "tamper.bin", 2048)
    registry.register("tamper_file", path)
    validator = RequestValidator(registry)

    action = PrefetchAction(file_id="tamper_file", offset_bytes=0, length_bytes=1024)
    assert validator.validate(action) is not None

    # Alter file size on disk behind the descriptor
    with open(path, "ab") as f:
        f.write(b"appended_data")

    # Validator must reject because file identity check detects size mismatch
    with pytest.raises(ValidationError, match="identity verification failed"):
        validator.validate(action)

    registry.close()


# ============================================================================
# Deduplicator Tests (Checkpoint 3)
# ============================================================================

from prefetch.deduplicator import (
    DEFAULT_DEDUPLICATION_WINDOW_SECONDS,
    DEFAULT_MAX_DEDUPLICATION_ENTRIES,
    RequestDeduplicator,
)


class MockClock:
    """Deterministic monotonic clock for timing tests without sleeping."""

    def __init__(self, initial_time: float = 1000.0) -> None:
        self.time = initial_time

    def __call__(self) -> float:
        return self.time

    def advance(self, seconds: float) -> None:
        self.time += seconds


def test_deduplicator_first_request_not_duplicate():
    clock = MockClock()
    dedup = RequestDeduplicator(time_provider=clock)
    action = PrefetchAction(file_id="f1", offset_bytes=0, length_bytes=4096)

    # First request must NOT be a duplicate
    assert not dedup.is_duplicate(action)
    assert len(dedup) == 1
    assert action in dedup


def test_deduplicator_identical_request_within_100ms_is_duplicate():
    clock = MockClock(100.0)
    dedup = RequestDeduplicator(time_provider=clock)
    action1 = PrefetchAction(file_id="f1", offset_bytes=4096, length_bytes=8192)
    action2 = PrefetchAction(file_id="f1", offset_bytes=4096, length_bytes=8192, request_id="req2")

    # First submission
    assert not dedup.is_duplicate(action1)

    # 50 ms later (well within 100 ms default window)
    clock.advance(0.050)
    assert dedup.is_duplicate(action2)

    # 95 ms later from start (still within 100 ms)
    clock.advance(0.045)
    assert dedup.is_duplicate(action1)


def test_deduplicator_request_after_expiry_not_duplicate():
    clock = MockClock(100.0)
    dedup = RequestDeduplicator(time_provider=clock)
    action = PrefetchAction(file_id="f1", offset_bytes=0, length_bytes=4096)

    assert not dedup.is_duplicate(action)

    # Advance beyond 100 ms window (100.0 + 0.101 = 100.101)
    clock.advance(0.101)

    # Should no longer be a duplicate, and re-records the action with new timestamp
    assert not dedup.is_duplicate(action)

    # 30 ms after new recording -> should now be a duplicate again
    clock.advance(0.030)
    assert dedup.is_duplicate(action)


def test_deduplicator_different_file_ids_not_duplicates():
    clock = MockClock()
    dedup = RequestDeduplicator(time_provider=clock)
    action1 = PrefetchAction(file_id="file_A", offset_bytes=0, length_bytes=4096)
    action2 = PrefetchAction(file_id="file_B", offset_bytes=0, length_bytes=4096)

    assert not dedup.is_duplicate(action1)
    assert not dedup.is_duplicate(action2)
    assert len(dedup) == 2


def test_deduplicator_different_offsets_not_duplicates():
    clock = MockClock()
    dedup = RequestDeduplicator(time_provider=clock)
    action1 = PrefetchAction(file_id="f1", offset_bytes=0, length_bytes=4096)
    action2 = PrefetchAction(file_id="f1", offset_bytes=4096, length_bytes=4096)

    assert not dedup.is_duplicate(action1)
    assert not dedup.is_duplicate(action2)


def test_deduplicator_different_lengths_not_duplicates():
    clock = MockClock()
    dedup = RequestDeduplicator(time_provider=clock)
    action1 = PrefetchAction(file_id="f1", offset_bytes=0, length_bytes=4096)
    action2 = PrefetchAction(file_id="f1", offset_bytes=0, length_bytes=8192)

    assert not dedup.is_duplicate(action1)
    assert not dedup.is_duplicate(action2)


def test_deduplicator_configurable_window():
    clock = MockClock(10.0)
    # Configure custom 500 ms window
    dedup = RequestDeduplicator(window_seconds=0.500, time_provider=clock)
    assert dedup.window_seconds == 0.500

    action = PrefetchAction(file_id="f1", offset_bytes=0, length_bytes=4096)
    assert not dedup.is_duplicate(action)

    # At 200 ms: duplicate under 500 ms window (refreshes timestamp to T=10.2)
    clock.advance(0.200)
    assert dedup.is_duplicate(action)

    # Advance beyond 500 ms after the refresh (10.2 + 0.501 = 10.701)
    clock.advance(0.501)
    assert not dedup.is_duplicate(action)


def test_deduplicator_invalid_configurations():
    with pytest.raises(ValueError, match="positive finite number"):
        RequestDeduplicator(window_seconds=0.0)

    with pytest.raises(ValueError, match="positive finite number"):
        RequestDeduplicator(window_seconds=-0.5)

    with pytest.raises(ValueError, match="positive finite number"):
        RequestDeduplicator(window_seconds=float("inf"))

    with pytest.raises(ValueError, match="positive finite number"):
        RequestDeduplicator(window_seconds=float("nan"))

    with pytest.raises(TypeError, match="positive float or int"):
        RequestDeduplicator(window_seconds=True)  # type: ignore

    with pytest.raises(TypeError, match="positive float or int"):
        RequestDeduplicator(window_seconds="0.1")  # type: ignore

    with pytest.raises(ValueError, match="positive integer"):
        RequestDeduplicator(max_entries=0)

    with pytest.raises(ValueError, match="positive integer"):
        RequestDeduplicator(max_entries=-10)

    with pytest.raises(TypeError, match="positive integer"):
        RequestDeduplicator(max_entries=True)  # type: ignore


def test_deduplicator_thread_safe_concurrent_requests():
    """Ensure concurrent identical requests across threads are safely synchronized."""
    dedup = RequestDeduplicator(window_seconds=1.0)
    action = PrefetchAction(file_id="concurrent_file", offset_bytes=0, length_bytes=4096)

    results = []
    barrier = threading.Barrier(10)

    def worker():
        barrier.wait()
        is_dup = dedup.is_duplicate(action)
        results.append(is_dup)

    threads = [threading.Thread(target=worker) for _ in range(10)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    # Exactly ONE thread must register the request (is_duplicate == False)
    # All other 9 threads must see it as a duplicate (is_duplicate == True)
    assert results.count(False) == 1
    assert results.count(True) == 9


def test_deduplicator_expired_entries_cleanup():
    clock = MockClock(10.0)
    dedup = RequestDeduplicator(window_seconds=0.100, time_provider=clock)

    actions = [
        PrefetchAction(file_id=f"file_{i}", offset_bytes=0, length_bytes=1024)
        for i in range(5)
    ]
    for act in actions:
        assert not dedup.is_duplicate(act)

    assert len(dedup) == 5

    # Advance past window
    clock.advance(0.150)

    # cleanup_expired should purge all 5 entries
    pruned = dedup.cleanup_expired()
    assert pruned == 5
    assert len(dedup) == 0


def test_deduplicator_capacity_pruning_avoids_unbounded_growth():
    clock = MockClock(10.0)
    # Max entries = 3
    dedup = RequestDeduplicator(window_seconds=0.100, max_entries=3, time_provider=clock)

    for i in range(3):
        dedup.is_duplicate(PrefetchAction(file_id=f"f_{i}", offset_bytes=0, length_bytes=1024))

    assert len(dedup) == 3

    # Advance clock past window so existing 3 entries expire
    clock.advance(0.200)

    # Adding a 4th entry exceeds max_entries (3), which triggers automatic prune
    dedup.is_duplicate(PrefetchAction(file_id="f_new", offset_bytes=0, length_bytes=1024))

    # Expired entries should have been pruned; only new entry remains
    assert len(dedup) == 1
    assert PrefetchAction(file_id="f_new", offset_bytes=0, length_bytes=1024) in dedup


def test_deduplicator_check_without_recording():
    clock = MockClock(10.0)
    dedup = RequestDeduplicator(time_provider=clock)
    action = PrefetchAction(file_id="f1", offset_bytes=0, length_bytes=1024)

    # Checking with record=False should not store the key
    assert not dedup.is_duplicate(action, record=False)
    assert len(dedup) == 0

    # Checking again still returns False
    assert not dedup.is_duplicate(action, record=False)
    assert len(dedup) == 0

    # Recording explicitly
    dedup.record(action)
    assert len(dedup) == 1
    assert dedup.is_duplicate(action, record=False)


def test_deduplicator_contains_and_clear():
    clock = MockClock(10.0)
    dedup = RequestDeduplicator(window_seconds=0.100, time_provider=clock)
    action = PrefetchAction(file_id="f1", offset_bytes=0, length_bytes=1024)

    assert action not in dedup
    dedup.record(action)
    assert action in dedup

    # Expired entry is not in dedup
    clock.advance(0.200)
    assert action not in dedup

    # Test clear
    dedup.record(action)
    assert len(dedup) == 1
    dedup.clear()
    assert len(dedup) == 0


def test_deduplicator_rejects_invalid_action_type():
    dedup = RequestDeduplicator()
    with pytest.raises(TypeError, match="Expected PrefetchAction or 3-tuple"):
        dedup.is_duplicate("not_an_action")  # type: ignore

    with pytest.raises(TypeError, match="Expected PrefetchAction or 3-tuple"):
        dedup.is_duplicate((1, 2))  # type: ignore



def test_deduplicator_capacity_with_no_expired_entries_evicts_oldest():
    """When cache is at capacity and NO entries have expired, the oldest entry is evicted."""
    clock = MockClock(10.0)
    # Capacity = 3, long window = 60s (no expiration will occur naturally)
    dedup = RequestDeduplicator(window_seconds=60.0, max_entries=3, time_provider=clock)

    a1 = PrefetchAction(file_id="f1", offset_bytes=0, length_bytes=1024)
    a2 = PrefetchAction(file_id="f1", offset_bytes=1024, length_bytes=1024)
    a3 = PrefetchAction(file_id="f1", offset_bytes=2048, length_bytes=1024)

    assert not dedup.is_duplicate(a1)
    clock.advance(1.0)
    assert not dedup.is_duplicate(a2)
    clock.advance(1.0)
    assert not dedup.is_duplicate(a3)

    # Exactly at capacity with 3 non-expired entries
    assert len(dedup) == 3
    assert a1 in dedup
    assert a2 in dedup
    assert a3 in dedup

    # Insert a 4th distinct entry at T=13.0
    clock.advance(1.0)
    a4 = PrefetchAction(file_id="f1", offset_bytes=3072, length_bytes=1024)
    assert not dedup.is_duplicate(a4)

    # Capacity must NOT be exceeded
    assert len(dedup) == 3

    # Oldest entry (a1) must have been evicted
    assert a1 not in dedup
    assert not dedup.is_duplicate(a1, record=False)

    # Newer entries (a2, a3, a4) must remain active
    assert a2 in dedup
    assert a3 in dedup
    assert a4 in dedup


def test_deduplicator_cache_size_never_exceeds_max_entries():
    """Ensure the cache size is strictly bounded by max_entries at all times."""
    clock = MockClock(100.0)
    max_cap = 5
    dedup = RequestDeduplicator(window_seconds=300.0, max_entries=max_cap, time_provider=clock)

    # Insert 30 distinct actions within the active window
    for i in range(30):
        clock.advance(0.1)
        action = PrefetchAction(file_id=f"file_{i}", offset_bytes=0, length_bytes=1024)
        dedup.is_duplicate(action)
        # Invariant check: size must never exceed max_entries
        assert len(dedup) <= max_cap

    # Final size must equal max_cap
    assert len(dedup) == max_cap


def test_deduplicator_expired_entries_cleaned_during_is_duplicate():
    """Ensure expired entries are automatically cleaned during normal is_duplicate() calls."""
    clock = MockClock(10.0)
    dedup = RequestDeduplicator(window_seconds=0.100, max_entries=100, time_provider=clock)

    a1 = PrefetchAction(file_id="f1", offset_bytes=0, length_bytes=1024)
    a2 = PrefetchAction(file_id="f2", offset_bytes=0, length_bytes=1024)
    dedup.is_duplicate(a1)
    dedup.is_duplicate(a2)
    assert len(dedup) == 2

    # Advance time past 100 ms expiration window (10.0 + 0.150 = 10.150)
    clock.advance(0.150)

    # At this point a1 and a2 are expired.
    # Calling is_duplicate on a new action a3 must clean up a1 and a2 automatically.
    a3 = PrefetchAction(file_id="f3", offset_bytes=0, length_bytes=1024)
    assert not dedup.is_duplicate(a3)

    # a1 and a2 were purged; only a3 remains
    assert len(dedup) == 1
    assert a1 not in dedup
    assert a2 not in dedup
    assert a3 in dedup



def test_deduplicator_sliding_window_refreshes_on_duplicate_hit():
    """Ensure duplicate checks refresh the key's timestamp and slide the window forward."""
    clock = MockClock(0.0)
    dedup = RequestDeduplicator(window_seconds=0.100, time_provider=clock)
    action = PrefetchAction(file_id="slide_file", offset_bytes=0, length_bytes=4096)

    # 1. Record an action at time 0 -> must not be a duplicate
    assert not dedup.is_duplicate(action)

    # 2. Check the same action at 0.09 seconds -> must be a duplicate
    clock.advance(0.090)  # T = 0.090
    assert dedup.is_duplicate(action)

    # 3. Check it again at 0.18 seconds (total 0.18s from start, but 0.09s from last check)
    # Must still be a duplicate because the previous check at T=0.090 refreshed its timestamp
    clock.advance(0.090)  # T = 0.180
    assert dedup.is_duplicate(action)

    # 4. Advance beyond 100 ms after the most recent duplicate check (T = 0.180 + 0.101 = 0.281)
    clock.advance(0.101)  # T = 0.281
    # Must no longer be a duplicate
    assert not dedup.is_duplicate(action)



# ============================================================================
# System-Call Abstraction Tests (Checkpoint 4)
# ============================================================================

import errno
import os
from unittest.mock import MagicMock

from prefetch.syscalls import (
    PrefetchSyscall,
    SyscallResult,
    is_posix_fadvise_supported,
)


def test_syscall_platform_support_check():
    supported = is_posix_fadvise_supported()
    assert isinstance(supported, bool)
    assert supported == (
        hasattr(os, "posix_fadvise") and hasattr(os, "POSIX_FADV_WILLNEED")
    )


def test_syscall_successful_mocked_submission(tmp_path):
    temp_file = _create_temp_file(tmp_path, "syscall_test.bin", 65536)
    fd = os.open(temp_file, os.O_RDONLY)
    try:
        mock_fn = MagicMock()
        syscall = PrefetchSyscall(syscall_fn=mock_fn)
        assert syscall.is_supported is True

        result = syscall.submit_prefetch(fd=fd, offset_bytes=4096, length_bytes=16384)

        assert isinstance(result, SyscallResult)
        assert result.success is True
        assert result.bytes_submitted == 16384
        assert result.duration_ns >= 0
        assert result.error is None
        assert result.error_code is None
        assert result.is_dry_run is False

        # Verify mock was called with exact expected arguments
        advice = getattr(os, "POSIX_FADV_WILLNEED", 4)
        mock_fn.assert_called_once_with(fd, 4096, 16384, advice)

        # Assert the descriptor remains open after the call
        st = os.fstat(fd)
        assert st.st_size == 65536
    finally:
        os.close(fd)


def test_syscall_rejects_closed_or_invalid_descriptor():
    mock_fn = MagicMock()
    syscall = PrefetchSyscall(syscall_fn=mock_fn)

    # Create and immediately close an fd so it is guaranteed closed
    r_fd, w_fd = os.pipe()
    os.close(r_fd)
    os.close(w_fd)

    # Calling submit_prefetch with the closed descriptor must return structured failure
    result = syscall.submit_prefetch(fd=r_fd, offset_bytes=0, length_bytes=4096)

    assert result.success is False
    assert result.bytes_submitted == 0
    assert result.error_code == errno.EBADF
    assert "Invalid or closed file descriptor" in (result.error or "")

    # Crucial assertion: the injected syscall must NOT have been invoked
    mock_fn.assert_not_called()


def test_syscall_dry_run_never_invokes_syscall():
    mock_fn = MagicMock()
    syscall = PrefetchSyscall(syscall_fn=mock_fn)

    result = syscall.submit_prefetch(fd=5, offset_bytes=0, length_bytes=8192, dry_run=True)

    assert result.success is True
    assert result.bytes_submitted == 8192
    assert result.is_dry_run is True
    assert result.error is None

    # Crucial assertion: the mock syscall must NOT have been called
    mock_fn.assert_not_called()


def test_syscall_handles_oserror_gracefully(tmp_path):
    temp_file = _create_temp_file(tmp_path, "oserror_test.bin", 8192)
    fd = os.open(temp_file, os.O_RDONLY)
    try:
        mock_fn = MagicMock(side_effect=OSError(errno.EIO, "Input/output error"))
        syscall = PrefetchSyscall(syscall_fn=mock_fn)

        result = syscall.submit_prefetch(fd=fd, offset_bytes=0, length_bytes=4096)

        assert result.success is False
        assert result.bytes_submitted == 0
        assert result.error_code == errno.EIO
        assert "Input/output error" in (result.error or "")
        assert str(errno.EIO) in (result.error or "")

        # Descriptor must remain open
        assert os.fstat(fd).st_size == 8192
    finally:
        os.close(fd)


def test_syscall_unsupported_platform():
    # Force unsupported platform simulation
    syscall = PrefetchSyscall(force_unsupported=True)
    assert syscall.is_supported is False

    result = syscall.submit_prefetch(fd=3, offset_bytes=0, length_bytes=4096)

    assert result.success is False
    assert result.bytes_submitted == 0
    assert "not supported on this platform" in (result.error or "")


def test_syscall_rejects_invalid_arguments_without_invoking_syscall():
    mock_fn = MagicMock()
    syscall = PrefetchSyscall(syscall_fn=mock_fn)

    # Invalid fd: float, str, bool
    res = syscall.submit_prefetch(fd="3", offset_bytes=0, length_bytes=4096)  # type: ignore
    assert not res.success
    assert "integer" in (res.error or "")

    res = syscall.submit_prefetch(fd=True, offset_bytes=0, length_bytes=4096)  # type: ignore
    assert not res.success

    # Negative offset
    res = syscall.submit_prefetch(fd=3, offset_bytes=-100, length_bytes=4096)
    assert not res.success
    assert "non-negative" in (res.error or "")

    # Non-positive length
    res = syscall.submit_prefetch(fd=3, offset_bytes=0, length_bytes=0)
    assert not res.success
    assert "positive" in (res.error or "")

    res = syscall.submit_prefetch(fd=3, offset_bytes=0, length_bytes=-512)
    assert not res.success

    mock_fn.assert_not_called()



# ============================================================================
# SafePrefetchExecutor Tests (Checkpoint 5)
# ============================================================================

from prefetch.deduplicator import DeduplicationToken
from prefetch.executor import (
    DEFAULT_BUDGET_WINDOW_SECONDS,
    DEFAULT_SUBMISSION_BUDGET_BYTES,
    ExecutionResult,
    ExecutionStatus,
    SafePrefetchExecutor,
    SubmissionBudgetManager,
)
from prefetch.registry import FileClosingError


def test_executor_normal_successful_submission(tmp_path):
    temp_file = _create_temp_file(tmp_path, "exec_normal.bin", 65536)
    registry = FileRegistry()
    registry.register("file_exec", temp_file)

    mock_syscall_fn = MagicMock()
    syscall = PrefetchSyscall(syscall_fn=mock_syscall_fn)
    executor = SafePrefetchExecutor(registry=registry, syscall=syscall)

    action = PrefetchAction(
        file_id="file_exec",
        offset_bytes=4096,
        length_bytes=8192,
        request_id="custom-req-001",
    )
    result = executor.execute(action)

    assert isinstance(result, ExecutionResult)
    assert result.status == ExecutionStatus.SUBMITTED.value
    assert result.request_id == "custom-req-001"
    assert result.file_id == "file_exec"
    assert result.offset_bytes == 4096
    assert result.length_bytes == 8192
    assert result.error is None
    assert result.useful_bytes is None
    assert result.wasted_bytes is None
    assert result.duration_us >= 0

    # Verify mock syscall was called with the descriptor
    entry = registry.get("file_exec")
    advice = getattr(os, "POSIX_FADV_WILLNEED", 4)
    mock_syscall_fn.assert_called_once_with(entry.fd, 4096, 8192, advice)

    executor.close(close_registry=True)


def test_executor_generates_request_id_when_omitted(tmp_path):
    temp_file = _create_temp_file(tmp_path, "exec_id.bin", 16384)
    registry = FileRegistry()
    registry.register("f_id", temp_file)

    mock_fn = MagicMock()
    executor = SafePrefetchExecutor(registry=registry, syscall=PrefetchSyscall(syscall_fn=mock_fn))

    action1 = PrefetchAction(file_id="f_id", offset_bytes=0, length_bytes=1024)
    action2 = PrefetchAction(file_id="f_id", offset_bytes=1024, length_bytes=1024)

    res1 = executor.execute(action1)
    res2 = executor.execute(action2)

    assert res1.request_id.startswith("req-")
    assert res2.request_id.startswith("req-")
    assert res1.request_id != res2.request_id

    executor.close(close_registry=True)


def test_executor_dry_run_mode(tmp_path):
    temp_file = _create_temp_file(tmp_path, "exec_dry.bin", 32768)
    registry = FileRegistry()
    registry.register("f_dry", temp_file)

    mock_fn = MagicMock()
    executor = SafePrefetchExecutor(
        registry=registry,
        syscall=PrefetchSyscall(syscall_fn=mock_fn),
        dry_run=True,
    )

    action = PrefetchAction(file_id="f_dry", offset_bytes=0, length_bytes=4096)
    result = executor.execute(action)

    assert result.status == ExecutionStatus.DRY_RUN.value
    assert result.error is None
    # Crucial guarantee: mock syscall must NOT have been called
    mock_fn.assert_not_called()

    executor.close(close_registry=True)


def test_executor_rejects_invalid_action(tmp_path):
    temp_file = _create_temp_file(tmp_path, "exec_inv.bin", 4096)
    registry = FileRegistry()
    registry.register("f_inv", temp_file)

    mock_fn = MagicMock()
    executor = SafePrefetchExecutor(registry=registry, syscall=PrefetchSyscall(syscall_fn=mock_fn))

    # Offset out of bounds (exceeds file size of 4096)
    action = PrefetchAction(file_id="f_inv", offset_bytes=5000, length_bytes=1024)
    result = executor.execute(action)

    assert result.status == ExecutionStatus.REJECTED.value
    assert "exceeds registered file size" in (result.error or "")
    mock_fn.assert_not_called()

    executor.close(close_registry=True)


def test_executor_rejects_unregistered_file():
    registry = FileRegistry()
    mock_fn = MagicMock()
    executor = SafePrefetchExecutor(registry=registry, syscall=PrefetchSyscall(syscall_fn=mock_fn))

    action = PrefetchAction(file_id="ghost_file", offset_bytes=0, length_bytes=1024)
    result = executor.execute(action)

    assert result.status == ExecutionStatus.REJECTED.value
    assert "not registered" in (result.error or "")
    mock_fn.assert_not_called()

    executor.close(close_registry=True)


def test_executor_rejects_duplicate_requests(tmp_path):
    temp_file = _create_temp_file(tmp_path, "exec_dup.bin", 32768)
    registry = FileRegistry()
    registry.register("f_dup", temp_file)

    mock_fn = MagicMock()
    executor = SafePrefetchExecutor(registry=registry, syscall=PrefetchSyscall(syscall_fn=mock_fn))

    action1 = PrefetchAction(file_id="f_dup", offset_bytes=0, length_bytes=4096, request_id="req1")
    action2 = PrefetchAction(file_id="f_dup", offset_bytes=0, length_bytes=4096, request_id="req2")

    res1 = executor.execute(action1)
    res2 = executor.execute(action2)

    assert res1.status == ExecutionStatus.SUBMITTED.value
    assert res2.status == ExecutionStatus.REJECTED.value
    assert "Duplicate request" in (res2.error or "")
    # Syscall must only be invoked once
    mock_fn.assert_called_once()

    executor.close(close_registry=True)


def test_executor_concurrent_identical_requests_atomic_dedup(tmp_path):
    """Ensure concurrent identical requests atomically reserve dedup so only 1 reaches syscall."""
    temp_file = _create_temp_file(tmp_path, "exec_concur.bin", 65536)
    registry = FileRegistry()
    registry.register("f_concur", temp_file)

    mock_fn = MagicMock()
    executor = SafePrefetchExecutor(registry=registry, syscall=PrefetchSyscall(syscall_fn=mock_fn))

    action = PrefetchAction(file_id="f_concur", offset_bytes=0, length_bytes=4096)
    results = []
    barrier = threading.Barrier(10)

    def worker():
        barrier.wait()
        res = executor.execute(action)
        results.append(res)

    threads = [threading.Thread(target=worker) for _ in range(10)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    submitted_count = sum(1 for r in results if r.status == ExecutionStatus.SUBMITTED.value)
    rejected_count = sum(1 for r in results if r.status == ExecutionStatus.REJECTED.value)

    assert submitted_count == 1
    assert rejected_count == 9
    mock_fn.assert_called_once()

    executor.close(close_registry=True)


def test_executor_enforces_submission_budget(tmp_path):
    temp_file = _create_temp_file(tmp_path, "exec_budget.bin", 128 * 1024)
    registry = FileRegistry()
    registry.register("f_bgt", temp_file)

    mock_fn = MagicMock()
    # Configure budget limit of 10,000 bytes
    executor = SafePrefetchExecutor(
        registry=registry,
        syscall=PrefetchSyscall(syscall_fn=mock_fn),
        budget_bytes=10000,
        budget_window_seconds=1.0,
    )

    action1 = PrefetchAction(file_id="f_bgt", offset_bytes=0, length_bytes=6000)
    action2 = PrefetchAction(file_id="f_bgt", offset_bytes=6000, length_bytes=6000)

    res1 = executor.execute(action1)
    res2 = executor.execute(action2)

    assert res1.status == ExecutionStatus.SUBMITTED.value
    assert res2.status == ExecutionStatus.REJECTED.value
    assert "Submission budget exceeded" in (res2.error or "")

    executor.close(close_registry=True)


def test_executor_budget_resets_after_window(tmp_path):
    clock = MockClock(10.0)
    temp_file = _create_temp_file(tmp_path, "exec_bgt_win.bin", 65536)
    registry = FileRegistry()
    registry.register("f_win", temp_file)

    mock_fn = MagicMock()
    executor = SafePrefetchExecutor(
        registry=registry,
        syscall=PrefetchSyscall(syscall_fn=mock_fn),
        budget_bytes=10000,
        budget_window_seconds=1.0,
        time_provider=clock,
    )

    action1 = PrefetchAction(file_id="f_win", offset_bytes=0, length_bytes=8000)
    res1 = executor.execute(action1)
    assert res1.status == ExecutionStatus.SUBMITTED.value

    # Immediate second request exceeds 10,000 budget (8000 + 8000 = 16000 > 10000)
    action2 = PrefetchAction(file_id="f_win", offset_bytes=8000, length_bytes=8000)
    res2 = executor.execute(action2)
    assert res2.status == ExecutionStatus.REJECTED.value

    # Advance clock past budget window (10.0 + 1.1 = 11.1)
    clock.advance(1.1)

    # Now budget has reset, so request succeeds
    res3 = executor.execute(action2)
    assert res3.status == ExecutionStatus.SUBMITTED.value

    executor.close(close_registry=True)


def test_executor_syscall_error_produces_error_status(tmp_path):
    temp_file = _create_temp_file(tmp_path, "exec_err.bin", 16384)
    registry = FileRegistry()
    registry.register("f_err", temp_file)

    mock_fn = MagicMock(side_effect=OSError(errno.EIO, "Kernel I/O failure"))
    executor = SafePrefetchExecutor(
        registry=registry,
        syscall=PrefetchSyscall(syscall_fn=mock_fn),
    )

    action = PrefetchAction(file_id="f_err", offset_bytes=0, length_bytes=4096)
    result = executor.execute(action)

    assert result.status == ExecutionStatus.ERROR.value
    assert "Kernel I/O failure" in (result.error or "")

    executor.close(close_registry=True)


def test_registry_unregister_timeout_keeps_descriptor_open_and_retryable(tmp_path):
    temp_file = _create_temp_file(tmp_path, "timeout_unreg.bin", 4096)
    registry = FileRegistry()
    entry = registry.register("f_time", temp_file)
    fd = entry.fd

    # Pin the file
    registry.acquire_pin("f_time")

    # Calling unregister with short timeout must timeout because pin is active
    with pytest.raises(TimeoutError, match="Timeout waiting for active pins"):
        registry.unregister("f_time", timeout=0.02)

    # Assert descriptor remains OPEN
    st = os.fstat(fd)
    assert st.st_size == 4096

    # New pin must be rejected because file is marked closing
    with pytest.raises(FileClosingError):
        registry.acquire_pin("f_time")

    # Release the pin
    registry.release_pin("f_time")

    # Retry unregister -> must now succeed and close descriptor
    registry.unregister("f_time", timeout=1.0)
    assert "f_time" not in registry

    # Descriptor must now be closed
    with pytest.raises(OSError):
        os.fstat(fd)

    registry.close()


def test_registry_close_timeout_keeps_pinned_descriptors_open_and_retryable(tmp_path):
    temp_file1 = _create_temp_file(tmp_path, "close_p1.bin", 4096)
    temp_file2 = _create_temp_file(tmp_path, "close_p2.bin", 4096)
    registry = FileRegistry()
    e1 = registry.register("f_pinned", temp_file1)
    e2 = registry.register("f_unpinned", temp_file2)
    fd1, fd2 = e1.fd, e2.fd

    # Pin file 1, leave file 2 unpinned
    registry.acquire_pin("f_pinned")

    # close() with timeout must timeout on f_pinned
    with pytest.raises(TimeoutError, match="Descriptors with active pins remain open"):
        registry.close(timeout=0.02)

    # Unpinned descriptor (fd2) was safely closed
    with pytest.raises(OSError):
        os.fstat(fd2)

    # Pinned descriptor (fd1) remains open for safety
    assert os.fstat(fd1).st_size == 4096

    # Unpin file 1
    registry.release_pin("f_pinned")

    # Retrying close() now succeeds and closes fd1
    registry.close(timeout=1.0)
    with pytest.raises(OSError):
        os.fstat(fd1)


def test_executor_shutdown_rejects_new_requests(tmp_path):
    temp_file = _create_temp_file(tmp_path, "shutdown.bin", 4096)
    registry = FileRegistry()
    registry.register("f_shut", temp_file)

    executor = SafePrefetchExecutor(registry=registry)
    executor.close(close_registry=False)

    action = PrefetchAction(file_id="f_shut", offset_bytes=0, length_bytes=1024)
    result = executor.execute(action)

    assert result.status == ExecutionStatus.REJECTED.value
    assert "shutting down" in (result.error or "")

    registry.close()


def test_executor_close_registry_flag(tmp_path):
    temp_file = _create_temp_file(tmp_path, "close_reg.bin", 4096)
    registry = FileRegistry()
    registry.register("f_cr", temp_file)

    # close_registry=False by default: registry remains open
    executor = SafePrefetchExecutor(registry=registry)
    executor.close(close_registry=False)
    assert not registry.is_closed
    assert "f_cr" in registry

    # close_registry=True: registry is closed
    executor.close(close_registry=True)
    assert registry.is_closed


def test_executor_logging_writes_valid_jsonl_matching_p5_schema(tmp_path):
    temp_file = _create_temp_file(tmp_path, "log_test.bin", 65536)
    registry = FileRegistry()
    registry.register("f_log", temp_file)

    log_file = tmp_path / "prefetch_exec.jsonl"
    mock_fn = MagicMock()
    executor = SafePrefetchExecutor(
        registry=registry,
        syscall=PrefetchSyscall(syscall_fn=mock_fn),
        log_path=log_file,
    )

    a1 = PrefetchAction(file_id="f_log", offset_bytes=0, length_bytes=4096)
    a2 = PrefetchAction(file_id="f_log", offset_bytes=0, length_bytes=4096)  # Duplicate!

    r1 = executor.execute(a1)
    r2 = executor.execute(a2)

    assert r1.status == ExecutionStatus.SUBMITTED.value
    assert r2.status == ExecutionStatus.REJECTED.value

    # Verify log file exists and contains valid JSON lines
    assert log_file.is_file()
    lines = log_file.read_text(encoding="utf-8").strip().splitlines()
    assert len(lines) == 2

    records = [json.loads(line) for line in lines]
    assert records[0]["status"] == "SUBMITTED"
    assert records[0]["length_bytes"] == 4096
    assert records[1]["status"] == "REJECTED"

    # Verify compatibility with Person 5's actual evaluator function!
    from evaluation.benchmark import load_prefetch_metrics
    p5_metrics = load_prefetch_metrics(log_file)
    assert p5_metrics["prefetch_requests"] == 2
    assert p5_metrics["prefetch_submitted_requests"] == 1
    assert p5_metrics["prefetch_submitted_bytes"] == 4096
    assert p5_metrics["prefetch_rejected_requests"] == 1
    assert p5_metrics["prefetch_dry_run_requests"] == 0
    assert p5_metrics["prefetch_error_requests"] == 0

    executor.close(close_registry=True)


def test_executor_logging_failure_does_not_alter_execution_result(tmp_path):
    temp_file = _create_temp_file(tmp_path, "log_fail.bin", 16384)
    registry = FileRegistry()
    registry.register("f_lf", temp_file)

    # Set log_path to an invalid path that cannot be written to (e.g. directory as file)
    bad_log_path = tmp_path / "a_directory_not_a_file"
    bad_log_path.mkdir()

    mock_fn = MagicMock()
    executor = SafePrefetchExecutor(
        registry=registry,
        syscall=PrefetchSyscall(syscall_fn=mock_fn),
        log_path=bad_log_path,  # trying to open a directory for appending raises IsADirectoryError (OSError)
    )

    action = PrefetchAction(file_id="f_lf", offset_bytes=0, length_bytes=4096)
    result = executor.execute(action)

    # Crucial assertion: result remains SUBMITTED despite logging failure
    assert result.status == ExecutionStatus.SUBMITTED.value
    assert result.error is None

    executor.close(close_registry=True)


def test_executor_action_with_throwing_request_id_handled_gracefully(tmp_path):
    temp_file = _create_temp_file(tmp_path, "throw_req.bin", 4096)
    registry = FileRegistry()
    registry.register("f_throw", temp_file)

    executor = SafePrefetchExecutor(registry=registry)

    class ThrowingRequestAction(PrefetchAction):
        def __init__(self):
            pass

        @property
        def file_id(self):
            return "f_throw"

        @property
        def offset_bytes(self):
            return 0

        @property
        def length_bytes(self):
            return 1024

        @property
        def request_id(self):
            raise RuntimeError("Explosive request_id property")

    action = ThrowingRequestAction()
    # Must not raise UnboundLocalError or crash; produces structured ExecutionResult
    result = executor.execute(action)

    assert result.status in (ExecutionStatus.REJECTED.value, ExecutionStatus.ERROR.value)
    assert "Explosive request_id property" in (result.error or "")
    # Fallback or auto-generated request_id was used safely without UnboundLocalError
    assert isinstance(result.request_id, str) and result.request_id.startswith("req-")
    assert result.file_id == "f_throw"
    assert result.offset_bytes == 0
    assert result.length_bytes == 1024

    # Verify JSON serialization matches Person 5 schema
    parsed = json.loads(result.to_json())
    assert parsed["status"] == result.status
    assert parsed["request_id"] == result.request_id
    assert parsed["file_id"] == "f_throw"

    executor.close(close_registry=True)


def test_executor_invalid_offset_and_length_types_sanitized_in_result(tmp_path):
    temp_file = _create_temp_file(tmp_path, "sanitize_test.bin", 8192)
    registry = FileRegistry()
    registry.register("f_san", temp_file)
    executor = SafePrefetchExecutor(registry=registry)

    # 1. offset_bytes is bool True (which in Python is int subclass)
    a1 = PrefetchAction(file_id="f_san", offset_bytes=True, length_bytes=1024)
    r1 = executor.execute(a1)
    assert r1.status == ExecutionStatus.REJECTED.value
    assert r1.offset_bytes == 0
    assert type(r1.offset_bytes) is int
    assert not isinstance(r1.offset_bytes, bool)

    # 2. length_bytes is bool False
    a2 = PrefetchAction(file_id="f_san", offset_bytes=0, length_bytes=False)
    r2 = executor.execute(a2)
    assert r2.status == ExecutionStatus.REJECTED.value
    assert r2.length_bytes == 0
    assert type(r2.length_bytes) is int
    assert not isinstance(r2.length_bytes, bool)

    # 3. offset_bytes is string, length_bytes is None
    a3 = PrefetchAction(file_id="f_san", offset_bytes="invalid", length_bytes=None)
    r3 = executor.execute(a3)
    assert r3.status == ExecutionStatus.REJECTED.value
    assert r3.offset_bytes == 0
    assert r3.length_bytes == 0
    assert type(r3.offset_bytes) is int
    assert type(r3.length_bytes) is int

    # 4. Confirm serialization produces valid Person 5 schema numbers
    j3 = json.loads(r3.to_json())
    assert j3["offset_bytes"] == 0
    assert j3["length_bytes"] == 0
    assert j3["status"] == "REJECTED"

    executor.close(close_registry=True)


def test_executor_successful_syscall_with_forced_dedup_commit_exception(tmp_path):
    temp_file = _create_temp_file(tmp_path, "forced_dedup.bin", 8192)
    registry = FileRegistry()
    registry.register("f_fdedup", temp_file)

    mock_syscall_fn = MagicMock()
    mock_syscall = PrefetchSyscall(syscall_fn=mock_syscall_fn)

    dedup = RequestDeduplicator()
    # Force deduplicator.commit to fail
    def failing_commit(token):
        raise RuntimeError("Forced dedup commit failure")
    dedup.commit = failing_commit

    executor = SafePrefetchExecutor(
        registry=registry,
        deduplicator=dedup,
        syscall=mock_syscall,
    )

    action = PrefetchAction(file_id="f_fdedup", offset_bytes=0, length_bytes=4096)
    result = executor.execute(action)

    # Crucial assertion: status must remain SUBMITTED because syscall succeeded
    assert result.status == ExecutionStatus.SUBMITTED.value
    assert mock_syscall_fn.call_count == 1
    # Error field must report bookkeeping warning without claiming advisory failed
    assert "Bookkeeping warning" in (result.error or "")
    assert "dedup commit error" in (result.error or "")

    # Dedup reservation must not remain stranded
    key = ("f_fdedup", 0, 4096)
    assert key not in dedup._reserved_keys

    # JSON serialization must remain valid
    parsed = json.loads(result.to_json())
    assert parsed["status"] == "SUBMITTED"

    executor.close(close_registry=True)


def test_executor_successful_syscall_with_forced_budget_commit_exception(tmp_path):
    temp_file = _create_temp_file(tmp_path, "forced_bgt.bin", 8192)
    registry = FileRegistry()
    registry.register("f_fbgt", temp_file)

    mock_syscall_fn = MagicMock()
    mock_syscall = PrefetchSyscall(syscall_fn=mock_syscall_fn)

    executor = SafePrefetchExecutor(
        registry=registry,
        syscall=mock_syscall,
    )

    # Force budget commit to fail
    def failing_commit(token, success):
        raise RuntimeError("Forced budget commit failure")
    executor.budget_manager.commit_reservation = failing_commit

    action = PrefetchAction(file_id="f_fbgt", offset_bytes=0, length_bytes=4096)
    result = executor.execute(action)

    # Status must remain SUBMITTED because kernel call succeeded
    assert result.status == ExecutionStatus.SUBMITTED.value
    assert mock_syscall_fn.call_count == 1
    assert "Bookkeeping warning" in (result.error or "")
    assert "budget commit error" in (result.error or "")

    # Crucial assertion: no budget reservation remains stranded
    assert len(executor.budget_manager._active_reservations) == 0
    assert executor.budget_manager._active_reserved_bytes == 0

    parsed = json.loads(result.to_json())
    assert parsed["status"] == "SUBMITTED"

    executor.close(close_registry=True)


def test_executor_all_results_serialize_matching_p5_schema(tmp_path):
    temp_file = _create_temp_file(tmp_path, "p5_schema.bin", 16384)
    registry = FileRegistry()
    registry.register("f_p5", temp_file)

    mock_syscall_fn = MagicMock()
    mock_syscall = PrefetchSyscall(syscall_fn=mock_syscall_fn)
    log_file = tmp_path / "p5_schema.jsonl"

    executor = SafePrefetchExecutor(
        registry=registry,
        syscall=mock_syscall,
        log_path=log_file,
    )

    # Generate SUBMITTED
    a_sub = PrefetchAction(file_id="f_p5", offset_bytes=0, length_bytes=2048)
    r_sub = executor.execute(a_sub)
    assert r_sub.status == ExecutionStatus.SUBMITTED.value

    # Generate REJECTED (duplicate)
    r_rej = executor.execute(a_sub)
    assert r_rej.status == ExecutionStatus.REJECTED.value

    # Generate DRY_RUN
    dry_exec = SafePrefetchExecutor(registry=registry, dry_run=True, log_path=log_file)
    a_dry = PrefetchAction(file_id="f_p5", offset_bytes=2048, length_bytes=2048)
    r_dry = dry_exec.execute(a_dry)
    assert r_dry.status == ExecutionStatus.DRY_RUN.value

    # Verify each result matches Person 5 fields
    from evaluation.benchmark import load_prefetch_metrics
    metrics = load_prefetch_metrics(log_file)
    assert metrics["prefetch_requests"] == 3
    assert metrics["prefetch_submitted_requests"] == 1
    assert metrics["prefetch_submitted_bytes"] == 2048
    assert metrics["prefetch_rejected_requests"] == 1
    assert metrics["prefetch_dry_run_requests"] == 1
    assert metrics["prefetch_error_requests"] == 0

    executor.close(close_registry=False)
    dry_exec.close(close_registry=True)
