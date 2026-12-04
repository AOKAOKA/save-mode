"""Workspace paths and private, atomic state for the optional hooks."""

import contextlib
import json
import os
import tempfile
import time
from pathlib import Path


def workspace_root(value=None):
    root = value or os.environ.get("CLAUDE_PROJECT_DIR") or Path(__file__).resolve().parents[1]
    return Path(root).resolve()


def private_dir(path):
    try:
        path.mkdir(mode=0o700, exist_ok=True)
    except FileNotFoundError:
        private_dir(path.parent)
        path.mkdir(mode=0o700, exist_ok=True)


@contextlib.contextmanager
def lock(path, timeout=2):
    # Do not silently run concurrent writers without a lock on unsupported hosts.
    try:
        import fcntl
    except ImportError as exc:
        raise OSError("Save Mode locking needs a POSIX host (or WSL)") from exc
    private_dir(path.parent)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    try:
        deadline = time.monotonic() + timeout
        while True:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.monotonic() >= deadline:
                    raise TimeoutError(f"Save Mode state busy: {path}") from None
                time.sleep(0.025)
        yield
    finally:
        os.close(fd)


def replace_bytes(path, data, *, durable=False, recheck=None):
    fd, tmp = tempfile.mkstemp(prefix=".save-mode-", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(data)
            stream.flush()
            if durable:
                os.fsync(stream.fileno())
            if recheck:
                recheck()
            os.replace(tmp, path)
            info = os.fstat(stream.fileno())
        if durable:
            # Some filesystems don't support syncing a directory.
            with contextlib.suppress(OSError):
                directory = os.open(path.parent, os.O_RDONLY)
                try:
                    os.fsync(directory)
                finally:
                    os.close(directory)
        return info
    finally:
        with contextlib.suppress(FileNotFoundError):
            os.unlink(tmp)


def read_rows(path):
    try:
        stream = path.open(encoding="utf-8", errors="replace")
    except FileNotFoundError:
        return []
    with stream:
        rows = []
        for line in stream:
            try:
                row = json.loads(line)
            except ValueError:
                continue
            if isinstance(row, dict):
                rows.append(row)
    return rows


def write_rows(path, rows):
    replace_bytes(path, "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows).encode("utf-8"))