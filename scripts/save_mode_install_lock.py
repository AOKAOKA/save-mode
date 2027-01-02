"""Cross-platform exclusive lock for skill install/uninstall operations."""

from __future__ import annotations

import contextlib
import os
import time
from pathlib import Path


def _ensure_private_dir(path: Path) -> None:
    """Create every missing level with 0700 even when host umask is 0022."""
    try:
        path.mkdir(mode=0o700)
    except FileNotFoundError:
        _ensure_private_dir(path.parent)
        path.mkdir(mode=0o700, exist_ok=True)
    except FileExistsError:
        pass


@contextlib.contextmanager
def install_lock(path: Path, timeout: float = 5.0):
    _ensure_private_dir(Path(path).parent)
    flags = os.O_RDWR | os.O_CREAT
    if hasattr(os, "O_BINARY"):
        flags |= os.O_BINARY
    if hasattr(os, "O_NOFOLLOW"):
        flags |= os.O_NOFOLLOW
    fd = os.open(path, flags, 0o600)
    locked = False
    try:
        deadline = time.monotonic() + timeout
        if os.name == "nt":
            import msvcrt
            # Never write into byte 0: another process holds a mandatory byte-range lock on it.
            # Windows allows locking byte ranges past EOF, so an empty file works fine.
            os.lseek(fd, 0, os.SEEK_SET)
            while True:
                try:
                    msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
                    locked = True
                    break
                except OSError:
                    if time.monotonic() >= deadline:
                        raise TimeoutError(f"Save Mode lock busy: {path}") from None
                    time.sleep(0.025)
            try:
                yield
            finally:
                os.lseek(fd, 0, os.SEEK_SET)
                msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
                locked = False
        else:
            import fcntl
            while True:
                try:
                    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    locked = True
                    break
                except BlockingIOError:
                    if time.monotonic() >= deadline:
                        raise TimeoutError(f"Save Mode lock busy: {path}") from None
                    time.sleep(0.025)
            yield
    finally:
        os.close(fd)
