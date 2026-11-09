"""System Call Abstraction for POSIX Advisory Disk I/O Prefetching.

Provides a safe, typed abstraction around os.posix_fadvise() using
os.POSIX_FADV_WILLNEED.

Key Operating System Semantics:
1. Advisory Nature:
   posix_fadvise(fd, offset, length, POSIX_FADV_WILLNEED) is strictly advisory
   and asynchronous. It instructs the Linux kernel to initiate background
   readahead for the specified page range.
2. Submission vs. Completion:
   A successful system call indicates ONLY that the advisory hint was accepted
   by the kernel (status: SUBMITTED). It does NOT imply that data has completed
   loading into RAM, nor does it guarantee that pages remain in memory if the
   system is under high memory pressure.
3. Platform Independence & Testability:
   Handles unsupported platforms gracefully without crashing.
   Supports dependency injection of the low-level system call function,
   allowing complete mockability without issuing real disk prefetch I/O in tests.
4. Descriptor Safety:
   Verifies that the file descriptor is currently open and valid via os.fstat()
   before invoking the system call. Does NOT close the descriptor or take
   ownership of it.
"""

from __future__ import annotations

import os
import time
from dataclasses import dataclass
from typing import Callable, Optional


def is_posix_fadvise_supported() -> bool:
    """Check whether os.posix_fadvise and POSIX_FADV_WILLNEED are available on this platform."""
    return hasattr(os, "posix_fadvise") and hasattr(os, "POSIX_FADV_WILLNEED")


@dataclass(frozen=True)
class SyscallResult:
    """Result of an advisory prefetch system call invocation.

    Attributes:
        success: True if the advisory call was successfully submitted or dry-run succeeded.
        bytes_submitted: Number of bytes requested for advisory prefetch (0 on error).
        duration_ns: Time taken to execute the advisory system call in nanoseconds.
        error: Descriptive error message if the call failed or platform unsupported; None on success.
        error_code: Operating system errno if an OSError occurred; None otherwise.
        is_dry_run: True if executed in dry-run mode (no actual syscall was invoked).
    """

    success: bool
    bytes_submitted: int
    duration_ns: int
    error: Optional[str] = None
    error_code: Optional[int] = None
    is_dry_run: bool = False


class PrefetchSyscall:
    """Safe abstraction for Linux/POSIX advisory prefetch system calls.

    Wraps os.posix_fadvise with POSIX_FADV_WILLNEED. Guarantees safe error handling,
    structured status reporting, platform capability validation, and dry-run execution.
    """

    def __init__(
        self,
        syscall_fn: Optional[Callable[[int, int, int, int], None]] = None,
        force_unsupported: bool = False,
    ) -> None:
        """Initialize the PrefetchSyscall abstraction.

        Args:
            syscall_fn: Low-level callable matching signature (fd, offset, length, advice).
                Defaults to os.posix_fadvise when available. Can be overridden in tests
                to mock system calls.
            force_unsupported: If True, simulates an unsupported OS platform even if
                posix_fadvise is natively present.
        """
        self._force_unsupported = force_unsupported

        if force_unsupported:
            self._supported = False
            self._syscall_fn = None
            self._advice = 0
        elif syscall_fn is not None:
            self._supported = True
            self._syscall_fn = syscall_fn
            self._advice = getattr(os, "POSIX_FADV_WILLNEED", 4)
        elif is_posix_fadvise_supported():
            self._supported = True
            self._syscall_fn = os.posix_fadvise
            self._advice = os.POSIX_FADV_WILLNEED
        else:
            self._supported = False
            self._syscall_fn = None
            self._advice = 0

    @property
    def is_supported(self) -> bool:
        """Return True if posix_fadvise is available on the current platform."""
        return self._supported

    def submit_prefetch(
        self,
        fd: int,
        offset_bytes: int,
        length_bytes: int,
        dry_run: bool = False,
    ) -> SyscallResult:
        """Submit an advisory prefetch request to the operating system kernel.

        Instructs the kernel to initiate background readahead for the byte range
        [offset_bytes, offset_bytes + length_bytes) via POSIX_FADV_WILLNEED.

        IMPORTANT:
        A return value with success=True indicates ONLY that the advisory hint
        was accepted by the kernel. It does NOT guarantee that the disk blocks
        have been loaded into physical RAM.

        Args:
            fd: Valid read-only file descriptor of a registered file.
            offset_bytes: Starting byte offset (must be non-negative).
            length_bytes: Length in bytes (must be positive).
            dry_run: If True, validates parameters without invoking the system call.

        Returns:
            SyscallResult containing submission status, duration, and error info.
        """
        # Validate argument types
        if type(fd) is not int or isinstance(fd, bool):
            return SyscallResult(
                success=False,
                bytes_submitted=0,
                duration_ns=0,
                error=f"File descriptor must be an integer, got {type(fd).__name__}",
            )

        if type(offset_bytes) is not int or isinstance(offset_bytes, bool) or offset_bytes < 0:
            return SyscallResult(
                success=False,
                bytes_submitted=0,
                duration_ns=0,
                error=f"offset_bytes must be a non-negative integer, got {offset_bytes!r}",
            )

        if type(length_bytes) is not int or isinstance(length_bytes, bool) or length_bytes <= 0:
            return SyscallResult(
                success=False,
                bytes_submitted=0,
                duration_ns=0,
                error=f"length_bytes must be a positive integer, got {length_bytes!r}",
            )

        # Handle dry-run mode: do not invoke any system call
        if dry_run:
            start_ns = time.perf_counter_ns()
            duration_ns = time.perf_counter_ns() - start_ns
            return SyscallResult(
                success=True,
                bytes_submitted=length_bytes,
                duration_ns=duration_ns,
                is_dry_run=True,
            )

        # Handle unsupported platform safely without raising exceptions
        if not self._supported or self._syscall_fn is None:
            return SyscallResult(
                success=False,
                bytes_submitted=0,
                duration_ns=0,
                error="os.posix_fadvise or POSIX_FADV_WILLNEED is not supported on this platform",
            )

        # Verify that the descriptor is currently open and valid before invoking syscall
        try:
            os.fstat(fd)
        except OSError as err:
            error_desc = err.strerror if err.strerror else str(err)
            return SyscallResult(
                success=False,
                bytes_submitted=0,
                duration_ns=0,
                error=f"Invalid or closed file descriptor {fd}: {error_desc} (errno {err.errno})",
                error_code=err.errno,
            )

        # Invoke advisory system call with high-resolution duration measurement
        start_ns = time.perf_counter_ns()
        try:
            self._syscall_fn(fd, offset_bytes, length_bytes, self._advice)
            duration_ns = time.perf_counter_ns() - start_ns
            return SyscallResult(
                success=True,
                bytes_submitted=length_bytes,
                duration_ns=duration_ns,
                error=None,
            )
        except OSError as err:
            duration_ns = time.perf_counter_ns() - start_ns
            error_desc = err.strerror if err.strerror else str(err)
            return SyscallResult(
                success=False,
                bytes_submitted=0,
                duration_ns=duration_ns,
                error=f"os.posix_fadvise failed: {error_desc} (errno {err.errno})",
                error_code=err.errno,
            )
