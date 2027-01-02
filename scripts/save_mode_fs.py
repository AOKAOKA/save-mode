"""Shared filesystem safety helpers for install, backup, restore and hooks."""

from __future__ import annotations

import os
import re
import shutil
import stat
import tempfile
from pathlib import Path

from save_mode_state import replace_bytes

WINDOWS_ABS = re.compile(r"^[A-Za-z]:[\\/]")
CONTROL = re.compile(r"[\x00-\x1f\x7f]")


def is_reparse_point(path: Path) -> bool:
    """True for symlinks and Windows junctions/reparse points."""
    try:
        info = path.lstat()
    except FileNotFoundError:
        return False
    if stat.S_ISLNK(info.st_mode):
        return True
    attrs = getattr(info, "st_file_attributes", 0)
    reparse = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)
    return bool(attrs & reparse)


def is_plain_file(path: Path) -> bool:
    try:
        return stat.S_ISREG(path.lstat().st_mode) and not is_reparse_point(path)
    except FileNotFoundError:
        return False


def is_plain_dir(path: Path) -> bool:
    try:
        return stat.S_ISDIR(path.lstat().st_mode) and not is_reparse_point(path)
    except FileNotFoundError:
        return False


def safe_rel(value: str, *, label: str = "路径") -> Path:
    if not isinstance(value, str) or not value or CONTROL.search(value):
        raise ValueError(f"{label}无效：{value!r}")
    if value.startswith(("\\\\", "//")) or WINDOWS_ABS.match(value):
        raise ValueError(f"{label}不能是绝对路径：{value}")
    rel = Path(value)
    if rel.is_absolute() or not rel.parts or any(part in {"..", "."} for part in rel.parts):
        raise ValueError(f"{label}越界：{value}")
    return rel


def path_within(path: Path, root: Path) -> bool:
    try:
        return path == root or path.is_relative_to(root)
    except ValueError:
        return False


def ensure_no_symlink_components(path: Path, *, root: Path | None = None) -> None:
    """Reject symlinks in the existing portion of *path*.

    When *root* is supplied, only components below that trusted root are checked.
    """
    if root is None:
        # System aliases such as /data/user/0 on Android are legitimate. Callers
        # that need component-by-component checks pass a trusted root explicitly.
        if is_reparse_point(path):
            raise ValueError(f"拒绝符号链接路径：{path}")
        return
    try:
        rel = path.relative_to(root)
    except ValueError as exc:
        raise ValueError(f"路径不在信任根内：{path}") from exc
    current = root
    parts = rel.parts
    if is_reparse_point(current):
        raise ValueError(f"拒绝符号链接路径：{current}")
    for part in parts:
        current = current / part
        if is_reparse_point(current):
            raise ValueError(f"拒绝符号链接路径：{current}")


def ensure_plain_file(path: Path) -> None:
    if not is_plain_file(path):
        raise ValueError(f"不是普通文件：{path}")


def ensure_plain_dir(path: Path) -> None:
    if not is_plain_dir(path):
        raise ValueError(f"不是普通目录：{path}")


def reject_symlink_tree(root: Path, skip_dirs: set[str] | None = None) -> None:
    """Reject any symlink/junction below *root* without following it."""
    if is_reparse_point(root):
        raise ValueError(f"拒绝符号链接目录：{root}")
    skip = skip_dirs or set()
    for current, dirs, files in os.walk(root, followlinks=False):
        base = Path(current)
        dirs[:] = [name for name in dirs if name not in skip]
        for name in list(dirs):
            candidate = base / name
            if is_reparse_point(candidate):
                raise ValueError(f"来源含符号链接目录：{candidate}")
        for name in files:
            candidate = base / name
            if is_reparse_point(candidate):
                raise ValueError(f"来源含符号链接文件：{candidate}")


def open_plain_file(path: Path):
    """Open a regular file without following a final symlink when supported."""
    flags = os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0)
    flags |= getattr(os, "O_NONBLOCK", 0)
    try:
        fd = os.open(path, flags)
    except OSError:
        ensure_plain_file(path)
        raise
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise ValueError(f"不是普通文件：{path}")
        return os.fdopen(fd, "rb")
    except BaseException:
        os.close(fd)
        raise


def read_plain_bytes(path: Path) -> bytes:
    with open_plain_file(path) as stream:
        return stream.read()


def atomic_write(path: Path, data: bytes, *, mode: int = 0o600, durable: bool = True) -> None:
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    ensure_no_symlink_components(path.parent)
    replace_bytes(path, data, durable=durable)
    os.chmod(path, mode)


def atomic_copy(src: Path, dst: Path, *, mode: int = 0o600, durable: bool = True) -> None:
    """Copy one regular file through a private temp file and atomic replace.

    The source is opened with O_NOFOLLOW where available. The destination symlink
    itself is replaced, never followed.
    """
    ensure_plain_file(src)
    dst.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    ensure_no_symlink_components(dst.parent)
    fd, tmp_name = tempfile.mkstemp(prefix=".save-mode-copy-", dir=dst.parent)
    tmp = Path(tmp_name)
    try:
        with open_plain_file(src) as source, os.fdopen(fd, "wb") as target:
            shutil.copyfileobj(source, target, 1024 * 1024)
            target.flush()
            if durable:
                os.fsync(target.fileno())
        os.chmod(tmp, mode)
        os.replace(tmp, dst)
    except BaseException:
        try:
            tmp.unlink()
        except OSError:
            pass
        raise


def unlink_plain_file(path: Path) -> None:
    if is_reparse_point(path):
        raise ValueError(f"拒绝删除符号链接：{path}")
    try:
        info = path.lstat()
    except FileNotFoundError:
        return
    if not stat.S_ISREG(info.st_mode):
        raise ValueError(f"不是普通文件：{path}")
    path.unlink()
