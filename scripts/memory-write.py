#!/usr/bin/env python3
"""写入一条长期记忆，检查敏感内容并自动同步索引。"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import re
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from save_mode_stdio import ensure_utf8_stdio
ensure_utf8_stdio()
from save_mode_memory import default_memory_dir
from save_mode_redact import REDACTIONS
from save_mode_state import lock, replace_bytes

NAME = re.compile(r"^[a-z0-9][a-z0-9-]{0,80}$")


def contains_secret(text: str) -> bool:
    return any(pattern.search(text) for pattern, _ in REDACTIONS)


def main() -> int:
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workspace", type=Path, default=Path.cwd())
    parser.add_argument("--memory-dir", type=Path)
    parser.add_argument("--name", required=True)
    parser.add_argument("--description", required=True)
    parser.add_argument("--type", choices=("user", "feedback", "project", "reference"), default="project")
    parser.add_argument("--body")
    parser.add_argument("--body-file", type=Path)
    parser.add_argument("--pin", action="store_true")
    parser.add_argument("--force", action="store_true")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    if not NAME.fullmatch(args.name):
        parser.error("--name 必须是小写字母、数字、连字符，且不超过 81 字符")
    if bool(args.body) == bool(args.body_file):
        parser.error("--body 与 --body-file 二选一")
    description = " ".join(args.description.strip().split())
    if not description:
        parser.error("记忆描述不能为空")
    if len(description) > 200:
        parser.error("记忆描述不能超过 200 字")
    if contains_secret(description):
        print("拒绝写入：描述疑似包含 API Key、令牌、口令或私钥。", file=sys.stderr)
        return 1
    body = args.body_file.read_text(encoding="utf-8") if args.body_file else args.body
    body = body.strip()
    if not body:
        parser.error("记忆正文不能为空")
    if contains_secret(body):
        print("拒绝写入：正文疑似包含 API Key、令牌、口令或私钥。请只保存引用，不保存明文。", file=sys.stderr)
        return 1
    workspace = args.workspace.resolve()
    raw_memory = args.memory_dir.expanduser() if args.memory_dir else default_memory_dir(workspace)
    if raw_memory.is_symlink():
        print(f"拒绝写入符号链接记忆目录：{raw_memory}", file=sys.stderr)
        return 1
    memory = raw_memory.resolve()
    for index_name in ("MEMORY.md", "MEMORY-INDEX.md"):
        if (memory / index_name).is_symlink():
            print(f"拒绝写入符号链接记忆索引：{memory / index_name}", file=sys.stderr)
            return 1
    target = memory / f"{args.name}.md"
    if target.is_symlink():
        print(f"拒绝覆盖符号链接记忆文件：{target}", file=sys.stderr)
        return 1
    now = dt.datetime.now().astimezone().isoformat(timespec="seconds")
    pinned = "true" if args.pin else "false"
    text = (
        f"---\nname: {args.name}\ndescription: {json.dumps(description, ensure_ascii=False)}\n"
        f"metadata:\n  type: {args.type}\n  modified: {now}\n  pinned: {pinned}\n---\n\n{body}\n"
    )
    if args.dry_run:
        print(json.dumps({"result": "dry-run", "path": str(target), "bytes": len(text.encode("utf-8"))}, ensure_ascii=False))
        return 0
    memory.mkdir(parents=True, exist_ok=True, mode=0o700)
    # Outer per-directory write lock: serializes target write + index sync + rollback so two
    # concurrent sessions never clobber each other's rollback or read a half-written file.
    # Lock order is always .memory-write.lock -> .memory-index.lock (never reversed), so no deadlock.
    with lock(memory / ".memory-write.lock", timeout=20):
        if target.is_symlink():
            print(f"拒绝覆盖符号链接记忆文件：{target}", file=sys.stderr)
            return 1
        if target.exists() and not args.force:
            print(f"记忆已存在，未覆盖：{target}", file=sys.stderr)
            return 1
        existed = target.exists()
        previous = target.read_bytes() if existed else None
        replace_bytes(target, text.encode("utf-8"))
        os.chmod(target, 0o600)
        sync = subprocess.run([sys.executable, "-I", str(HERE / "memory-index-sync.py"),
                               "--workspace", str(workspace), "--memory-dir", str(memory),
                               "--refresh", "--only", target.name],
                              capture_output=True, text=True, encoding="utf-8", errors="replace")
        if sync.returncode != 0:
            if existed and previous is not None:
                replace_bytes(target, previous)
                os.chmod(target, 0o600)
            else:
                target.unlink(missing_ok=True)
            print(f"记忆写入失败，已回滚：{sync.stderr or sync.stdout}", file=sys.stderr)
            return 1
    print(json.dumps({"result": "saved", "path": str(target), "index_sync": sync.stdout.strip()}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
