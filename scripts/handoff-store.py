#!/usr/bin/env python3
"""Read, save and restore a handoff; auto-backup direct edits before they happen."""

import argparse
import datetime
import hashlib
import json
import os
import re
import stat
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.dont_write_bytecode = True
sys.path.insert(0, str(HERE))
from save_mode_stdio import ensure_utf8_stdio
ensure_utf8_stdio()
from save_mode_state import lock, replace_bytes, workspace_root

MAX_LINES = 120
MAX_BYTES = 12_000
READ_LIMIT = 1024 * 1024  # Allow repairing an oversized legacy handoff.
REVISION = re.compile(r"[0-9a-f]{64}-[0-9a-f]{24}")
O_NOFOLLOW = getattr(os, "O_NOFOLLOW", 0)
O_NONBLOCK = getattr(os, "O_NONBLOCK", 0)


class Conflict(Exception):
    pass


def digest(data):
    return hashlib.sha256(data).hexdigest()


def signature(info):
    return info.st_dev, info.st_ino, info.st_ctime_ns, info.st_mtime_ns, info.st_size


def revision(info, data):
    # A restored copy of identical bytes still gets a fresh revision.
    return f"{digest(data)}-{digest(repr(signature(info)).encode())[:24]}"


def same_file(before, after, nt=None):
    # Windows fstat vs path stat/lstat may report different st_ino for the same open file.
    is_nt = (os.name == "nt") if nt is None else nt
    if is_nt:
        return before.st_size == after.st_size and before.st_mtime_ns == after.st_mtime_ns
    return signature(before) == signature(after)


def snapshot(path):
    try:
        fd = os.open(path, os.O_RDONLY | O_NONBLOCK | O_NOFOLLOW)
    except FileNotFoundError:
        return "missing", None
    with os.fdopen(fd, "rb") as stream:
        info = os.fstat(stream.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_size > READ_LIMIT:
            raise ValueError(f"expected a regular file of at most {READ_LIMIT} bytes: {path}")
        data = stream.read(READ_LIMIT + 1)
        try:
            current = path.stat() if os.name == "nt" else path.lstat()
            unchanged = same_file(info, current)
        except FileNotFoundError:
            unchanged = False
        if not unchanged or len(data) != info.st_size:
            raise Conflict(f"file changed while reading; reopen it: {path}")
    return revision(info, data), data


def validate(data):
    if len(data) > MAX_BYTES:
        raise ValueError(f"handoff exceeds {MAX_BYTES} bytes; archive old entries first")
    text = data.decode("utf-8")
    if not text.strip() or "\0" in text:
        raise ValueError("handoff must be nonempty UTF-8 Markdown without NUL bytes")
    if len(text.splitlines()) > MAX_LINES:
        raise ValueError(f"handoff exceeds {MAX_LINES} lines; archive old entries first")


def check_expected(path, expected, actual):
    if expected != actual:
        raise Conflict(f"revision conflict: {path}\ncurrent revision: {actual}\n"
                       "No overwrite. Reread the handoff and merge your draft before retrying.")


def store(path, backups, expected, data):
    validate(data)
    seen, old = snapshot(path)
    check_expected(path, expected, seen)
    if old == data:
        return {"result": "unchanged", "revision": seen}
    backup = backups / f"{seen}.md" if old is not None else None
    if backup is not None:
        replace_bytes(backup, old, durable=True)
    replace_bytes(path, data, durable=True,
                  recheck=lambda: check_expected(path, expected, snapshot(path)[0]))
    # Compute revision with the exact same snapshot() used by `read`, after rename settles ctime.
    saved_rev, _ = snapshot(path)
    return {"result": "saved", "revision": saved_rev, "backup": str(backup) if backup else None}


def guard(path):
    event = json.load(sys.stdin)
    if event.get("tool_name") not in {"Write", "Edit", "MultiEdit"}:
        return
    name = event.get("tool_input", {}).get("file_path")
    if not isinstance(name, str) or not name:
        return
    target = Path(event.get("cwd") or Path.cwd()) / name
    if target.parent.resolve() / target.name != path and target.resolve() != path:
        return
    try:
        backups = path.parent / ".hooks" / "handoff-store" / "direct-edit"
        with lock(backups / ".lock", timeout=5):
            seen, old = snapshot(path)
            if old is not None:
                backups.mkdir(parents=True, exist_ok=True, mode=0o700)
                stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S-%f")
                backup = backups / f"{stamp}-{seen[:12]}.md"
                replace_bytes(backup, old, durable=False)
                os.chmod(backup, 0o600)
    except (OSError, RuntimeError, ValueError, Conflict) as exc:
        print(json.dumps({"hookSpecificOutput": {
            "hookEventName": "PreToolUse", "permissionDecision": "deny",
            "permissionDecisionReason": f"HANDOFF 自动备份失败，拒绝直接编辑：{exc}",
        }}))


def version_arg(value):
    if not REVISION.fullmatch(value):
        raise argparse.ArgumentTypeError("invalid revision")
    return value


def expected_arg(value):
    return value if value == "missing" else version_arg(value)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workspace", type=Path)
    parser.add_argument("--handoff", type=Path)
    verbs = parser.add_subparsers(dest="action", required=True)
    for action in ("read", "history", "guard"):
        verbs.add_parser(action)
    for action in ("save", "restore"):
        verbs.add_parser(action).add_argument("--expect", required=True, type=expected_arg)
    verbs.choices["save"].add_argument("--from", dest="draft", required=True, type=Path)
    verbs.choices["restore"].add_argument("--version", required=True, type=version_arg)
    args = parser.parse_args()
    path = args.handoff or workspace_root(args.workspace) / "assistant" / "HANDOFF.md"
    path = path.parent.resolve() / path.name
    if args.action == "guard":
        try:
            guard(path)
        except (AttributeError, OSError, RuntimeError, TypeError, ValueError):
            pass  # A malformed hook event must not block unrelated edits.
        return 0

    backups = path.parent / ".hooks" / "handoff-store" / path.name
    with lock(backups / ".lock", timeout=5):
        receipt = {"save_mode": args.action, "path": str(path)}
        text = ""
        if args.action == "read":
            seen, data = snapshot(path)
            result = "missing"
            if data is not None:
                try:
                    text, result = data.decode("utf-8"), "read"
                except UnicodeDecodeError:
                    result = "unreadable"  # Retain the revision so a restore is possible.
            receipt.update(revision=seen, result=result)
        elif args.action == "history":
            versions = []
            for entry in backups.glob("*.md"):
                if not REVISION.fullmatch(entry.stem) or entry.is_symlink() or not entry.is_file():
                    continue
                info = entry.stat()
                versions.append((info.st_mtime_ns, {"version": entry.stem, "path": str(entry),
                    "bytes": info.st_size, "saved_at": datetime.datetime.fromtimestamp(info.st_mtime).astimezone().isoformat()}))
            receipt["versions"] = [row for _, row in sorted(versions, key=lambda pair: pair[0], reverse=True)]
        else:
            if args.action == "save":
                _, data = snapshot(args.draft)
                if data is None:
                    raise ValueError(f"draft does not exist: {args.draft}")
            else:
                _, data = snapshot(backups / f"{args.version}.md")
                if data is None or digest(data) != args.version.split("-", 1)[0]:
                    raise ValueError("backup missing or corrupt; nothing was restored")
            receipt.update(store(path, backups, args.expect, data))
        print(json.dumps(receipt, ensure_ascii=False))
        sys.stdout.write(text)
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Conflict as exc:
        print(exc, file=sys.stderr)
        sys.exit(3)
    except (OSError, RuntimeError, ValueError) as exc:
        print(exc, file=sys.stderr)
        sys.exit(1)
