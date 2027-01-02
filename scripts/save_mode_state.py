"""Workspace paths and private, atomic state for the optional hooks."""

import contextlib
import json
import os
import tempfile
from pathlib import Path

from save_mode_install_lock import install_lock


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
    """Cross-platform exclusive lock shared with install/uninstall."""
    with install_lock(Path(path), timeout=timeout):
        yield


def replace_bytes(path, data, *, durable=False, recheck=None):
    fd, tmp = tempfile.mkstemp(prefix=".save-mode-", dir=path.parent)
    try:
        # Close the write handle BEFORE os.replace: Windows refuses to replace an open file.
        with os.fdopen(fd, "wb") as stream:
            stream.write(data)
            stream.flush()
            if durable:
                os.fsync(stream.fileno())
            # Capture metadata from the same fstat API snapshot() uses, before closing.
            info = os.fstat(stream.fileno())
        if recheck:
            recheck()
        if os.name == "nt":
            import time
            for attempt in range(5):
                try:
                    os.replace(tmp, path)
                    break
                except PermissionError:
                    if attempt == 4:
                        raise
                    time.sleep(0.02 * (attempt + 1))
        else:
            os.replace(tmp, path)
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