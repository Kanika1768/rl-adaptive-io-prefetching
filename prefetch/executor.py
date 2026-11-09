"""Safe Prefetch Executor for RL-based Disk I/O Prefetching.

Coordinates registered file identity, strict action validation, sliding-window
duplicate suppression, application-level submission budgeting, and advisory
system call execution.

Conforms to Person 5's exact evaluation schema and status values:
    SUBMITTED, DRY_RUN, REJECTED, ERROR.
"""

from __future__ import annotations

import json
import logging
import os
import threading
import time
import uuid
from collections import deque
from dataclasses import dataclass
from enum import Enum
from pathlib import Path
from typing import Any, Callable, Deque, Dict, Optional, Tuple

from prefetch.deduplicator import DeduplicationToken, RequestDeduplicator
from prefetch.registry import (
    FileClosingError,
    FileNotFoundInRegistryError,
    FileRegistry,
    RegisteredFile,
    RegistryError,
)
from prefetch.syscalls import PrefetchSyscall, SyscallResult
from prefetch.validator import (
    PrefetchAction,
    RequestValidator,
    ValidationError,
)

logger = logging.getLogger(__name__)

# Default submission budget: 32 MiB within a 1.0 second sliding window
DEFAULT_SUBMISSION_BUDGET_BYTES: int = 32 * 1024 * 1024
DEFAULT_BUDGET_WINDOW_SECONDS: float = 1.0


class ExecutionStatus(str, Enum):
    """Execution status strings conforming strictly to Person 5's evaluator."""

    SUBMITTED = "SUBMITTED"
    DRY_RUN = "DRY_RUN"
    REJECTED = "REJECTED"
    ERROR = "ERROR"


@dataclass(frozen=True)
class ExecutionResult:
    """Structured prefetch execution result compatible with Person 5 evaluation.

    Attributes:
        request_id: Unique request identifier string.
        timestamp_ns: Unix wall-clock timestamp of request arrival in nanoseconds.
        file_id: Logical registered file identifier.
        offset_bytes: Starting byte offset requested.
        length_bytes: Requested prefetch length in bytes.
        status: Execution status string (SUBMITTED, DRY_RUN, REJECTED, or ERROR).
        duration_us: Execution latency in microseconds.
        error: Descriptive error message if status is REJECTED or ERROR; None otherwise.
        useful_bytes: Measured cache hits from later consumption; None if unavailable.
        wasted_bytes: Prefetched bytes evicted without use; None if unavailable.
    """

    request_id: str
    timestamp_ns: int
    file_id: str
    offset_bytes: int
    length_bytes: int
    status: str
    duration_us: int
    error: Optional[str] = None
    useful_bytes: Optional[int] = None
    wasted_bytes: Optional[int] = None

    def to_dict(self) -> Dict[str, Any]:
        """Serialize result to a dictionary matching Person 5's expected schema."""
        return {
            "request_id": self.request_id,
            "timestamp_ns": self.timestamp_ns,
            "file_id": self.file_id,
            "offset_bytes": self.offset_bytes,
            "length_bytes": self.length_bytes,
            "status": self.status,
            "duration_us": self.duration_us,
            "error": self.error,
            "useful_bytes": self.useful_bytes,
            "wasted_bytes": self.wasted_bytes,
        }

    def to_json(self) -> str:
        """Serialize result to a single JSON line."""
        return json.dumps(self.to_dict())


@dataclass(frozen=True)
class BudgetReservationToken:
    """Unique token representing reserved byte capacity before system call execution."""

    token_id: str
    bytes_reserved: int


class SubmissionBudgetManager:
    """Thread-safe rate-limiting sliding-window submission budget manager.

    Maintains an application-level submission budget over a configurable time window.
    Accounts for both in-flight reserved bytes and recent successful submissions.
    """

    def __init__(
        self,
        budget_bytes: int = DEFAULT_SUBMISSION_BUDGET_BYTES,
        window_seconds: float = DEFAULT_BUDGET_WINDOW_SECONDS,
        time_provider: Optional[Callable[[], float]] = None,
    ) -> None:
        if budget_bytes <= 0:
            raise ValueError("budget_bytes must be a positive integer")
        if window_seconds <= 0:
            raise ValueError("window_seconds must be a positive float")

        self._budget_bytes = budget_bytes
        self._window_seconds = window_seconds
        self._time_provider = time_provider or time.monotonic

        self._lock = threading.Lock()
        # Active in-flight reservations: token_id -> BudgetReservationToken
        self._active_reservations: Dict[str, BudgetReservationToken] = {}
        self._active_reserved_bytes: int = 0
        # History of successful submissions: deque of (monotonic_timestamp, bytes)
        self._submission_history: Deque[Tuple[float, int]] = deque()
        self._active_submitted_bytes: int = 0

    @property
    def budget_bytes(self) -> int:
        return self._budget_bytes

    @property
    def window_seconds(self) -> float:
        return self._window_seconds

    def _purge_expired_locked(self, now: float) -> None:
        """Evict submissions older than the sliding window."""
        cutoff = now - self._window_seconds
        while self._submission_history and self._submission_history[0][0] <= cutoff:
            _, bytes_count = self._submission_history.popleft()
            self._active_submitted_bytes -= bytes_count

    def acquire_reservation(self, length_bytes: int) -> Optional[BudgetReservationToken]:
        """Atomically check capacity and reserve bytes before invoking the syscall.

        Returns:
            BudgetReservationToken if capacity is available; None if budget exceeded.
        """
        now = self._time_provider()
        with self._lock:
            self._purge_expired_locked(now)

            total_load = self._active_reserved_bytes + self._active_submitted_bytes
            if total_load + length_bytes > self._budget_bytes:
                return None

            token_id = f"bgt-{uuid.uuid4().hex}"
            token = BudgetReservationToken(token_id=token_id, bytes_reserved=length_bytes)
            self._active_reservations[token_id] = token
            self._active_reserved_bytes += length_bytes
            return token

    def commit_reservation(self, token: BudgetReservationToken, success: bool) -> None:
        """Commit or release a reservation after the syscall returns.

        Args:
            token: Reservation token returned by acquire_reservation.
            success: True if the syscall succeeded; False if failed or cancelled.
        """
        now = self._time_provider()
        with self._lock:
            if token.token_id not in self._active_reservations:
                return

            del self._active_reservations[token.token_id]
            self._active_reserved_bytes -= token.bytes_reserved

            if success:
                self._submission_history.append((now, token.bytes_reserved))
                self._active_submitted_bytes += token.bytes_reserved

            self._purge_expired_locked(now)

    def release_reservation(self, token: BudgetReservationToken) -> None:
        """Release a reservation without recording a submission (e.g. on error)."""
        with self._lock:
            if token.token_id in self._active_reservations:
                del self._active_reservations[token.token_id]
                self._active_reserved_bytes -= token.bytes_reserved


class SafePrefetchExecutor:
    """Safe, thread-safe executor for RL-based disk I/O prefetching.

    Guarantees:
    1. Lease before validation: Descriptors are pinned before validation and cannot
       be closed or reused during prefetch execution.
    2. Atomic duplicate reservation: Prevents concurrent identical requests from both
       reaching the kernel.
    3. Application-level submission budget: Rate-limits advisory submissions without
       holding locks during system calls.
    4. Exact Person 5 JSONL schema and status compatibility.
    5. Clean, decoupled logging: Log file errors do not alter execution status.
    6. Non-intrusive shutdown: Does not close externally supplied registries by default.
    """

    def __init__(
        self,
        registry: FileRegistry,
        validator: Optional[RequestValidator] = None,
        deduplicator: Optional[RequestDeduplicator] = None,
        syscall: Optional[PrefetchSyscall] = None,
        budget_bytes: int = DEFAULT_SUBMISSION_BUDGET_BYTES,
        budget_window_seconds: float = DEFAULT_BUDGET_WINDOW_SECONDS,
        dry_run: bool = False,
        log_path: Optional[Path | str] = None,
        time_provider: Optional[Callable[[], float]] = None,
    ) -> None:
        if not isinstance(registry, FileRegistry):
            raise TypeError(f"Expected FileRegistry, got {type(registry).__name__}")

        self._registry = registry
        self._validator = validator if validator is not None else RequestValidator(registry)
        self._deduplicator = deduplicator if deduplicator is not None else RequestDeduplicator()
        self._syscall = syscall if syscall is not None else PrefetchSyscall()
        self._dry_run = bool(dry_run)
        self._log_path = Path(log_path).resolve() if log_path else None
        self._time_provider = time_provider or time.monotonic

        self._budget = SubmissionBudgetManager(
            budget_bytes=budget_bytes,
            window_seconds=budget_window_seconds,
            time_provider=self._time_provider,
        )

        self._executor_lock = threading.Lock()
        self._executor_cond = threading.Condition(self._executor_lock)
        self._in_flight_ops: int = 0
        self._closing: bool = False
        self._closed: bool = False
        self._auto_id_counter: int = 0

        # Initialize log directory and file if log_path is provided
        if self._log_path:
            self._log_path.parent.mkdir(parents=True, exist_ok=True)
            self._log_file_lock = threading.Lock()

    @property
    def is_dry_run(self) -> bool:
        return self._dry_run

    @property
    def budget_manager(self) -> SubmissionBudgetManager:
        return self._budget

    def _next_request_id_locked(self) -> str:
        """Generate a sequential unique request ID assuming _executor_lock is held."""
        self._auto_id_counter += 1
        return f"req-{self._auto_id_counter:08d}"

    def _next_request_id(self) -> str:
        """Generate a sequential unique request ID."""
        with self._executor_lock:
            return self._next_request_id_locked()

    def _append_log(self, result: ExecutionResult) -> None:
        """Safely append a result line to the JSONL log file.

        Logging failures are caught and logged as warnings; they do not alter
        the execution result status or crash the executor.
        """
        if not self._log_path:
            return

        try:
            with self._log_file_lock:
                with open(self._log_path, "a", encoding="utf-8") as stream:
                    stream.write(result.to_json() + "\n")
        except OSError as err:
            logger.warning(
                "Failed to write prefetch result %s to log file %s: %s",
                result.request_id,
                self._log_path,
                err,
            )

    def execute(self, action: PrefetchAction) -> ExecutionResult:
        """Execute a prefetch action through the complete safety pipeline.

        Execution Pipeline:
        1. In-flight slot acquisition (rejected if executor is closing).
        2. Request ID & timing initialization.
        3. Registry lease (pinning descriptor before validation).
        4. Validation against the pinned entry.
        5. If dry-run: bypasses deduplication & budget, simulates syscall.
        6. Live mode:
           - Atomic deduplication key reservation.
           - Application-level budget reservation.
           - Advisory syscall execution (outside all locks).
           - Commit/release of reservations based on syscall success.
        7. Release lease.
        8. JSONL logging (within in-flight lifecycle).
        9. Decrement in-flight slot.
        10. Return ExecutionResult.
        """
        start_perf = time.perf_counter_ns()
        timestamp_ns = time.time_ns()

        # Step 1: Executor in-flight tracking
        with self._executor_lock:
            if self._closing:
                req_id = getattr(action, "request_id", None) or self._next_request_id_locked()
                f_id = getattr(action, "file_id", "unknown")
                off = getattr(action, "offset_bytes", 0)
                length = getattr(action, "length_bytes", 0)
                dur_us = max(0, (time.perf_counter_ns() - start_perf) // 1000)
                return ExecutionResult(
                    request_id=req_id,
                    timestamp_ns=timestamp_ns,
                    file_id=str(f_id),
                    offset_bytes=int(off) if isinstance(off, int) else 0,
                    length_bytes=int(length) if isinstance(length, int) else 0,
                    status=ExecutionStatus.REJECTED.value,
                    duration_us=dur_us,
                    error="Executor is shutting down; new requests rejected",
                )
            self._in_flight_ops += 1

        # Fallback request ID generated safely before entering main try block
        req_id = "req-uninitialized"
        try:
            # Step 2: Request ID initialization
            if isinstance(action, PrefetchAction):
                try:
                    supplied_id = action.request_id
                    req_id = (
                        str(supplied_id)
                        if (supplied_id is not None and str(supplied_id).strip())
                        else self._next_request_id()
                    )
                except Exception:
                    req_id = self._next_request_id()
            else:
                req_id = self._next_request_id()

            # Basic action object check before leasing
            if not isinstance(action, PrefetchAction):
                dur_us = max(0, (time.perf_counter_ns() - start_perf) // 1000)
                result = ExecutionResult(
                    request_id=req_id,
                    timestamp_ns=timestamp_ns,
                    file_id="unknown",
                    offset_bytes=0,
                    length_bytes=0,
                    status=ExecutionStatus.REJECTED.value,
                    duration_us=dur_us,
                    error=f"Expected PrefetchAction, got {type(action).__name__}",
                )
                self._append_log(result)
                return result

            # Step 3: Acquire registry lease BEFORE validation
            try:
                lease_cm = self._registry.lease(action.file_id)
                pinned_entry = lease_cm.__enter__()
            except (FileNotFoundInRegistryError, FileClosingError, RegistryError, Exception) as err:
                dur_us = max(0, (time.perf_counter_ns() - start_perf) // 1000)
                try:
                    raw_fid = getattr(action, "file_id", "unknown")
                    clean_fid = str(raw_fid) if raw_fid is not None else "unknown"
                except Exception:
                    clean_fid = "unknown"

                try:
                    raw_off = getattr(action, "offset_bytes", 0)
                    clean_offset = (
                        raw_off
                        if (isinstance(raw_off, int) and not isinstance(raw_off, bool))
                        else 0
                    )
                except Exception:
                    clean_offset = 0

                try:
                    raw_len = getattr(action, "length_bytes", 0)
                    clean_length = (
                        raw_len
                        if (isinstance(raw_len, int) and not isinstance(raw_len, bool))
                        else 0
                    )
                except Exception:
                    clean_length = 0

                result = ExecutionResult(
                    request_id=req_id,
                    timestamp_ns=timestamp_ns,
                    file_id=clean_fid,
                    offset_bytes=clean_offset,
                    length_bytes=clean_length,
                    status=ExecutionStatus.REJECTED.value,
                    duration_us=dur_us,
                    error=f"Cannot acquire descriptor lease for '{clean_fid}': {err}",
                )
                self._append_log(result)
                return result

            try:
                # Step 4: Validate against the pinned entry
                try:
                    self._validator.validate(action, registered_file=pinned_entry)
                except ValidationError as err:
                    dur_us = max(0, (time.perf_counter_ns() - start_perf) // 1000)
                    try:
                        raw_off = getattr(action, "offset_bytes", 0)
                        clean_offset = (
                            raw_off
                            if (isinstance(raw_off, int) and not isinstance(raw_off, bool))
                            else 0
                        )
                    except Exception:
                        clean_offset = 0

                    try:
                        raw_len = getattr(action, "length_bytes", 0)
                        clean_length = (
                            raw_len
                            if (isinstance(raw_len, int) and not isinstance(raw_len, bool))
                            else 0
                        )
                    except Exception:
                        clean_length = 0

                    try:
                        raw_fid = getattr(action, "file_id", "unknown")
                        clean_fid = str(raw_fid) if raw_fid is not None else "unknown"
                    except Exception:
                        clean_fid = "unknown"

                    result = ExecutionResult(
                        request_id=req_id,
                        timestamp_ns=timestamp_ns,
                        file_id=clean_fid,
                        offset_bytes=clean_offset,
                        length_bytes=clean_length,
                        status=ExecutionStatus.REJECTED.value,
                        duration_us=dur_us,
                        error=f"Validation error: {err}",
                    )
                    self._append_log(result)
                    return result

                # Step 5: Dry-Run path
                if self._dry_run:
                    syscall_res = self._syscall.submit_prefetch(
                        pinned_entry.fd,
                        action.offset_bytes,
                        action.length_bytes,
                        dry_run=True,
                    )
                    dur_us = max(0, (time.perf_counter_ns() - start_perf) // 1000)
                    result = ExecutionResult(
                        request_id=req_id,
                        timestamp_ns=timestamp_ns,
                        file_id=action.file_id,
                        offset_bytes=action.offset_bytes,
                        length_bytes=action.length_bytes,
                        status=ExecutionStatus.DRY_RUN.value,
                        duration_us=dur_us,
                        error=None,
                    )
                    self._append_log(result)
                    return result

                # Step 6: Live Mode — Atomic Deduplication Reservation
                dedup_token = self._deduplicator.reserve(action)
                if dedup_token is None:
                    dur_us = max(0, (time.perf_counter_ns() - start_perf) // 1000)
                    result = ExecutionResult(
                        request_id=req_id,
                        timestamp_ns=timestamp_ns,
                        file_id=action.file_id,
                        offset_bytes=action.offset_bytes,
                        length_bytes=action.length_bytes,
                        status=ExecutionStatus.REJECTED.value,
                        duration_us=dur_us,
                        error="Duplicate request within suppression window",
                    )
                    self._append_log(result)
                    return result

                # Step 7: Live Mode — Atomic Submission Budget Reservation
                budget_token = self._budget.acquire_reservation(action.length_bytes)
                if budget_token is None:
                    self._deduplicator.release(dedup_token)
                    dur_us = max(0, (time.perf_counter_ns() - start_perf) // 1000)
                    result = ExecutionResult(
                        request_id=req_id,
                        timestamp_ns=timestamp_ns,
                        file_id=action.file_id,
                        offset_bytes=action.offset_bytes,
                        length_bytes=action.length_bytes,
                        status=ExecutionStatus.REJECTED.value,
                        duration_us=dur_us,
                        error=f"Submission budget exceeded ({self._budget.budget_bytes} bytes / {self._budget.window_seconds}s)",
                    )
                    self._append_log(result)
                    return result

                # Step 8: Invoke System Call (OUTSIDE all locks)
                try:
                    syscall_res = self._syscall.submit_prefetch(
                        pinned_entry.fd,
                        action.offset_bytes,
                        action.length_bytes,
                        dry_run=False,
                    )
                except Exception as err:
                    syscall_res = SyscallResult(
                        success=False,
                        bytes_submitted=0,
                        duration_ns=0,
                        error=f"Unexpected failure executing prefetch: {err}",
                    )

                dur_us = max(0, (time.perf_counter_ns() - start_perf) // 1000)

                # Step 9: Commit / Release Reservations
                if syscall_res.success:
                    # Establish SUBMITTED status immediately: kernel has accepted the advisory request
                    status_str = ExecutionStatus.SUBMITTED.value
                    err_msg = None
                    accounting_warnings = []

                    # Commit budget reservation
                    try:
                        self._budget.commit_reservation(budget_token, success=True)
                    except Exception as bgt_err:
                        logger.warning("Failed to commit budget reservation: %s", bgt_err)
                        accounting_warnings.append(f"budget commit error: {bgt_err}")
                        # Ensure budget reservation is not silently stranded if commit fails
                        try:
                            self._budget.release_reservation(budget_token)
                        except Exception:
                            pass

                    # Commit deduplication reservation
                    try:
                        self._deduplicator.commit(dedup_token)
                    except Exception as dedup_err:
                        logger.warning("Failed to commit deduplicator reservation: %s", dedup_err)
                        accounting_warnings.append(f"dedup commit error: {dedup_err}")
                        # Ensure dedup reservation is not silently stranded if commit fails
                        try:
                            self._deduplicator.release(dedup_token)
                        except Exception:
                            pass

                    # Report accounting failures separately without changing SUBMITTED status
                    if accounting_warnings:
                        err_msg = f"Bookkeeping warning: {'; '.join(accounting_warnings)}"
                else:
                    self._budget.release_reservation(budget_token)
                    self._deduplicator.release(dedup_token)
                    status_str = ExecutionStatus.ERROR.value
                    err_msg = syscall_res.error or "Prefetch system call failed"

                result = ExecutionResult(
                    request_id=req_id,
                    timestamp_ns=timestamp_ns,
                    file_id=str(action.file_id),
                    offset_bytes=action.offset_bytes,
                    length_bytes=action.length_bytes,
                    status=status_str,
                    duration_us=dur_us,
                    error=err_msg,
                )
                self._append_log(result)
                return result

            finally:
                # Release the descriptor lease
                lease_cm.__exit__(None, None, None)

        except Exception as unhandled_err:
            dur_us = max(0, (time.perf_counter_ns() - start_perf) // 1000)
            try:
                raw_fid = getattr(action, "file_id", "unknown")
                clean_fid = str(raw_fid) if raw_fid is not None else "unknown"
            except Exception:
                clean_fid = "unknown"

            try:
                raw_off = getattr(action, "offset_bytes", 0)
                clean_offset = (
                    raw_off
                    if (isinstance(raw_off, int) and not isinstance(raw_off, bool))
                    else 0
                )
            except Exception:
                clean_offset = 0

            try:
                raw_len = getattr(action, "length_bytes", 0)
                clean_length = (
                    raw_len
                    if (isinstance(raw_len, int) and not isinstance(raw_len, bool))
                    else 0
                )
            except Exception:
                clean_length = 0

            result = ExecutionResult(
                request_id=req_id,
                timestamp_ns=timestamp_ns,
                file_id=clean_fid,
                offset_bytes=clean_offset,
                length_bytes=clean_length,
                status=ExecutionStatus.ERROR.value,
                duration_us=dur_us,
                error=f"Unexpected internal executor error: {unhandled_err}",
            )
            self._append_log(result)
            return result

        finally:
            # Step 11: Decrement in-flight slot
            with self._executor_lock:
                self._in_flight_ops -= 1
                if self._in_flight_ops == 0:
                    self._executor_cond.notify_all()

    def close(
        self,
        timeout: Optional[float] = 2.0,
        close_registry: bool = False,
    ) -> None:
        """Shut down the executor cleanly, waiting for in-flight operations to drain.

        Args:
            timeout: Maximum seconds to wait for in-flight operations.
            close_registry: If True, also invokes registry.close(timeout).
                Defaults to False so external registries are not closed unintentionally.

        Raises:
            TimeoutError: If in-flight operations do not drain within timeout.
                Executor remains closed to new requests; call close() again to retry.
        """
        with self._executor_lock:
            self._closing = True

            deadline = time.monotonic() + timeout if timeout is not None else None
            while self._in_flight_ops > 0:
                if deadline is not None:
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        raise TimeoutError(
                            f"Timeout waiting for {self._in_flight_ops} in-flight operations to drain. "
                            "Executor remains closing; call close() again to retry."
                        )
                    self._executor_cond.wait(remaining)
                else:
                    self._executor_cond.wait()

            self._closed = True

        if close_registry:
            remaining_timeout = (
                max(0.01, deadline - time.monotonic()) if deadline is not None else None
            )
            self._registry.close(timeout=remaining_timeout)

    def __enter__(self) -> "SafePrefetchExecutor":
        return self

    def __exit__(self, exc_type, exc_val, exc_tb) -> None:
        self.close()
