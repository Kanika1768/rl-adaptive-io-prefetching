"""Safe Registered File Manager for RL-based Disk I/O Prefetching.

Maintains an authenticated registry of allowed files, holds their read-only
file descriptors open to prevent time-of-check to time-of-use (TOCTOU) races,
and verifies file identity (device ID, inode number, and file size) using
fstat on the actual descriptor rather than trusting filesystem paths.

Ownership and Synchronization Model:
1. Exclusive Ownership:
   FileRegistry maintains exclusive ownership of registered file descriptors.
   External components (RL agent, feature extractor, evaluation, or background
   threads) must treat registered descriptors as borrowed handles and MUST NEVER
   invoke os.close() directly on them.
2. In-Flight Reference Pinning & Lease:
   To coordinate descriptor lifetime with active operations, callers acquire a
   lease/pin before using a descriptor. While pinned, descriptors are never closed.
3. Two-Phase Closing and Unregistration:
   When unregistering or closing, files are marked closing immediately, blocking
   new leases. Cleanup waits for existing in-flight pins to drain. If a timeout
   occurs, descriptors remain open and files remain unavailable for new pins,
   allowing subsequent cleanup calls to retry and finish safely.
"""

from __future__ import annotations

import os
import stat
import threading
import time
import warnings
from collections import defaultdict
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, Iterator, List, Optional, Set


class RegistryError(Exception):
    """Base exception for all registry-related errors."""


class DuplicateFileError(RegistryError):
    """Raised when registering a file_id that already exists in the registry."""


class FileNotFoundInRegistryError(RegistryError):
    """Raised when accessing a file_id that is not registered."""


class FileClosingError(RegistryError):
    """Raised when attempting to lease or access a file currently marked for unregistration."""


class InvalidFileError(RegistryError):
    """Raised when a file path cannot be opened, is non-regular, or fd is invalid."""


class FileIdentityError(RegistryError):
    """Raised when file identity checks fail (e.g., device, inode, or size mismatch)."""


@dataclass(frozen=True)
class RegisteredFile:
    """Immutable representation of a registered, verified file.

    Attributes:
        file_id: Logical identifier assigned to the file (e.g., 'dataset_train').
        path: Resolved canonical filesystem path.
        file_size: Size of the file in bytes at time of registration.
        device_id: Device ID (st_dev) from os.fstat().
        inode: Inode number (st_ino) from os.fstat().
        fd: Open read-only file descriptor. Borrowed handle owned by FileRegistry;
            external callers must NEVER close or mutate this descriptor directly.
    """

    file_id: str
    path: Path
    file_size: int
    device_id: int
    inode: int
    fd: int


class FileRegistry:
    """Thread-safe registry for files eligible for prefetching.

    The RL agent must never supply arbitrary filesystem paths to the executor.
    Instead, target files are registered upfront with logical file IDs.
    The registry opens and retains read-only file descriptors, ensuring:
    1. The path cannot be swapped out underneath the prefetcher (TOCTOU safety).
    2. Operations are restricted strictly to approved regular files.
    3. File descriptors are tracked and safely closed upon unregistering or shutdown.
    4. Active descriptor lease/pinning prevents closing descriptors while operations
       are actively in flight.
    """

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._pin_condition = threading.Condition(self._lock)
        self._entries: Dict[str, RegisteredFile] = {}
        self._active_pins: Dict[str, int] = defaultdict(int)
        self._closing_files: Set[str] = set()
        self._closed: bool = False

    @property
    def is_closed(self) -> bool:
        """Return True if the registry has been closed."""
        with self._lock:
            return self._closed

    def _safe_close_entry(self, entry: RegisteredFile) -> bool:
        """Safely close a registered file descriptor with defense-in-depth verification.

        Returns:
            True if the descriptor was verified and closed; False otherwise.
        """
        try:
            st = os.fstat(entry.fd)
        except OSError:
            # Descriptor is already closed or invalid (EBADF); nothing to close.
            return False

        # Verify descriptor ownership: device and inode must match registration
        if st.st_dev == entry.device_id and st.st_ino == entry.inode:
            try:
                os.close(entry.fd)
                return True
            except OSError:
                return False

        return False

    def register(self, file_id: str, path: str | Path) -> RegisteredFile:
        """Register a file path under a unique file_id."""
        if not isinstance(file_id, str) or not file_id.strip():
            raise ValueError("file_id must be a non-empty string")

        with self._lock:
            if self._closed:
                raise RegistryError("Cannot register files: FileRegistry is closed")

            if file_id in self._entries:
                raise DuplicateFileError(
                    f"File ID '{file_id}' is already registered with path '{self._entries[file_id].path}'"
                )

            resolved_path = Path(path).resolve()
            flags = os.O_RDONLY
            if hasattr(os, "O_CLOEXEC"):
                flags |= os.O_CLOEXEC

            try:
                fd = os.open(resolved_path, flags)
            except OSError as err:
                raise InvalidFileError(
                    f"Cannot open file '{resolved_path}' in read-only mode: {err}"
                ) from err

            try:
                st = os.fstat(fd)
                if not stat.S_ISREG(st.st_mode):
                    raise InvalidFileError(
                        f"Path '{resolved_path}' is not a regular file (mode: {oct(st.st_mode)})"
                    )

                entry = RegisteredFile(
                    file_id=file_id,
                    path=resolved_path,
                    file_size=st.st_size,
                    device_id=st.st_dev,
                    inode=st.st_ino,
                    fd=fd,
                )
                self._entries[file_id] = entry
                return entry
            except Exception:
                try:
                    os.close(fd)
                except OSError:
                    pass
                raise

    def get(self, file_id: str) -> RegisteredFile:
        """Retrieve a registered file entry by file_id."""
        with self._lock:
            if self._closed:
                raise RegistryError("Cannot access registry: FileRegistry is closed")
            if file_id in self._closing_files:
                raise FileClosingError(f"File ID '{file_id}' is currently closing")
            entry = self._entries.get(file_id)
            if entry is None:
                raise FileNotFoundInRegistryError(
                    f"File ID '{file_id}' is not registered"
                )
            return entry

    def verify_file(self, file_id: str) -> RegisteredFile:
        """Verify the integrity and identity of a registered file."""
        with self._lock:
            if self._closed:
                raise RegistryError("Cannot verify file: FileRegistry is closed")
            if file_id in self._closing_files:
                raise FileClosingError(f"File ID '{file_id}' is currently closing")

            entry = self._entries.get(file_id)
            if entry is None:
                raise FileNotFoundInRegistryError(f"File ID '{file_id}' is not registered")

            try:
                st = os.fstat(entry.fd)
            except OSError as err:
                raise InvalidFileError(
                    f"Descriptor {entry.fd} for file ID '{file_id}' is invalid or closed: {err}"
                ) from err

            if not stat.S_ISREG(st.st_mode):
                raise FileIdentityError(
                    f"File ID '{file_id}' is no longer a regular file"
                )

            if st.st_dev != entry.device_id:
                raise FileIdentityError(
                    f"Device ID mismatch for '{file_id}': registered {entry.device_id}, current {st.st_dev}"
                )

            if st.st_ino != entry.inode:
                raise FileIdentityError(
                    f"Inode mismatch for '{file_id}': registered {entry.inode}, current {st.st_ino}"
                )

            if st.st_size != entry.file_size:
                raise FileIdentityError(
                    f"File size mismatch for '{file_id}': registered {entry.file_size} bytes, current {st.st_size} bytes"
                )

            return entry

    def acquire_pin(self, file_id: str) -> RegisteredFile:
        """Pin a registered file for active in-flight execution.

        Increments the pin counter, preventing descriptor closure during use.
        """
        with self._lock:
            if self._closed:
                raise RegistryError("Cannot acquire lease: FileRegistry is closed")
            if file_id in self._closing_files:
                raise FileClosingError(f"File ID '{file_id}' is closing; cannot acquire new lease")

            entry = self.verify_file(file_id)
            self._active_pins[file_id] += 1
            return entry

    def release_pin(self, file_id: str) -> None:
        """Release an active pin on a registered file and notify waiters."""
        with self._lock:
            if self._active_pins[file_id] > 0:
                self._active_pins[file_id] -= 1
                if self._active_pins[file_id] == 0:
                    self._pin_condition.notify_all()

    @contextmanager
    def lease(self, file_id: str) -> Iterator[RegisteredFile]:
        """Context manager leasing a verified file descriptor safely.

        Guarantees that the descriptor cannot be closed while inside the with-block.
        """
        entry = self.acquire_pin(file_id)
        try:
            yield entry
        finally:
            self.release_pin(file_id)

    def unregister(self, file_id: str, timeout: Optional[float] = None) -> None:
        """Unregister a file and close its descriptor once active pins drain.

        If timeout expires while pins remain active:
        - The descriptor remains open.
        - The file remains marked in _closing_files (rejecting new leases).
        - A TimeoutError is raised.
        - Subsequent unregister() calls can resume waiting and complete cleanup.
        """
        with self._lock:
            if self._closed:
                raise RegistryError("Cannot unregister file: FileRegistry is closed")

            if file_id not in self._entries:
                raise FileNotFoundInRegistryError(
                    f"Cannot unregister '{file_id}': not found in registry"
                )

            self._closing_files.add(file_id)

            deadline = time.monotonic() + timeout if timeout is not None else None
            while self._active_pins.get(file_id, 0) > 0:
                if deadline is not None:
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        raise TimeoutError(
                            f"Timeout waiting for active pins to drain on '{file_id}'. "
                            "Descriptor remains open for safety; call unregister() again to resume."
                        )
                    self._pin_condition.wait(remaining)
                else:
                    self._pin_condition.wait()

            # All pins drained to zero; only one thread pops and closes
            entry = self._entries.pop(file_id, None)
            self._closing_files.discard(file_id)
            self._active_pins.pop(file_id, None)

            if entry is not None:
                self._safe_close_entry(entry)

    def _close_unpinned_entries_locked(self) -> None:
        """Close entries with zero active pins while holding the registry lock."""
        unpinned = [
            fid for fid in list(self._entries.keys())
            if self._active_pins.get(fid, 0) == 0
        ]
        for fid in unpinned:
            entry = self._entries.pop(fid, None)
            self._closing_files.discard(fid)
            self._active_pins.pop(fid, None)
            if entry is not None:
                self._safe_close_entry(entry)

    def close(self, timeout: Optional[float] = None) -> None:
        """Close all registered descriptors, draining in-flight pins safely.

        If a timeout expires, descriptors with active pins remain open and the
        registry remains closed to new operations. Calling close() again resumes
        waiting.
        """
        with self._lock:
            self._closed = True

            for fid in self._entries:
                self._closing_files.add(fid)

            deadline = time.monotonic() + timeout if timeout is not None else None
            while any(self._active_pins.get(fid, 0) > 0 for fid in self._entries):
                if deadline is not None:
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        self._close_unpinned_entries_locked()
                        raise TimeoutError(
                            "Timeout waiting for active pins to drain during close(). "
                            "Descriptors with active pins remain open; call close() again to retry."
                        )
                    self._pin_condition.wait(remaining)
                else:
                    self._pin_condition.wait()

            self._close_unpinned_entries_locked()
            self._closing_files.clear()

    def __contains__(self, file_id: str) -> bool:
        with self._lock:
            if self._closed or file_id in self._closing_files:
                return False
            return file_id in self._entries

    def __len__(self) -> int:
        with self._lock:
            return len(self._entries)

    def list_files(self) -> List[str]:
        """Return a list of all currently registered active file IDs."""
        with self._lock:
            if self._closed:
                return []
            return [fid for fid in self._entries.keys() if fid not in self._closing_files]

    def __enter__(self) -> "FileRegistry":
        return self

    def __exit__(self, exc_type, exc_val, exc_tb) -> None:
        self.close()

    def __del__(self) -> None:
        if not getattr(self, "_closed", True) and getattr(self, "_entries", None):
            warnings.warn(
                f"Unclosed FileRegistry with {len(self._entries)} registered file(s). "
                "FileRegistry does not perform resource cleanup in a destructor; "
                "use a context manager ('with FileRegistry():') or call 'close()' explicitly.",
                ResourceWarning,
                source=self,
            )
