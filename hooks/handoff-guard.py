#!/usr/bin/env python3
"""PostToolUse 钩子：记录交接条每次写入的版本，超限时提醒。

- 只在 Write / Edit / MultiEdit 命中 HANDOFF 时动作。
- 追加一条 JSONL 版本记录（时间、会话、工具、sha256、行数、字节数）。
- 超过 120 行 / 12KB 时输出 systemMessage，提醒把旧内容移到归档。
- 任何异常都不影响工具结果。

用法（在 .claude/settings.json 里）：
    "PostToolUse": [{
        "matcher": "Write|Edit|MultiEdit",
        "hooks": [{
            "type": "command",
            "command": "python3 -I ./hooks/handoff-guard.py",
            "timeout": 10
        }]
    }]
"""

from __future__ import annotations

import argparse
import datetime
import hashlib
import json
import os
import sys
from pathlib import Path

try:
    import fcntl
except ImportError:  # pragma: no cover
    fcntl = None


def find_workspace() -> Path:
    candidates = [Path.cwd(), *Path(__file__).resolve().parents]
    for path in candidates:
        if (path / "assistant" / "HANDOFF.md").is_file() or (path / ".claude").is_dir():
            return path
    return Path.cwd()


def now_iso() -> str:
    return datetime.datetime.now().astimezone().isoformat(timespec="seconds")


def resolve_path(value: object, cwd: str) -> str:
    text = str(value or "").strip()
    if not text:
        return ""
    path = Path(text)
    if not path.is_absolute():
        path = Path(cwd) / path
    try:
        return str(path.resolve())
    except Exception:
        return str(path)


def append_jsonl(path: Path, record: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    line = json.dumps(record, ensure_ascii=False) + "\n"
    with path.open("a", encoding="utf-8") as handle:
        if fcntl is not None:
            fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
        handle.write(line)
        if fcntl is not None:
            fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--workspace", help="工作区根目录（默认自动查找）")
    parser.add_argument("--handoff", help="交接条路径（默认 <workspace>/assistant/HANDOFF.md）")
    parser.add_argument("--state-dir", help="状态目录（默认 <workspace>/assistant/.hooks）")
    parser.add_argument("--max-lines", type=int, default=120)
    parser.add_argument("--max-bytes", type=int, default=12000)
    args = parser.parse_args()

    try:
        event = json.load(sys.stdin)
    except Exception:
        return 0
    tool_input = event.get("tool_input") or {}
    if not isinstance(tool_input, dict):
        return 0

    workspace = Path(args.workspace).resolve() if args.workspace else find_workspace()
    handoff = Path(args.handoff).resolve() if args.handoff else (
        workspace / "assistant" / "HANDOFF.md"
    )
    state = Path(args.state_dir).resolve() if args.state_dir else (
        workspace / "assistant" / ".hooks"
    )
    cwd = str(event.get("cwd") or workspace)
    target = resolve_path(tool_input.get("file_path"), cwd)
    if target != str(handoff):
        return 0

    try:
        data = handoff.read_bytes()
    except OSError:
        return 0

    text = data.decode("utf-8", errors="replace")
    lines = text.splitlines()
    record = {
        "ts": now_iso(),
        "session_id": str(event.get("session_id") or ""),
        "tool": str(event.get("tool_name") or ""),
        "sha256": hashlib.sha256(data).hexdigest(),
        "lines": len(lines),
        "bytes": len(data),
    }

    try:
        append_jsonl(state / "handoff-history.jsonl", record)
        latest = state / "handoff-last.json"
        tmp = latest.with_name(latest.name + ".tmp")
        tmp.write_text(json.dumps(record, ensure_ascii=False) + "\n", encoding="utf-8")
        os.chmod(tmp, 0o600)
        os.replace(tmp, latest)
    except Exception:
        pass

    over_lines = args.max_lines > 0 and len(lines) > args.max_lines
    over_bytes = args.max_bytes > 0 and len(data) > args.max_bytes
    if over_lines or over_bytes:
        message = (
            "交接条已超过上限（当前 %d 行 / %d 字节，上限 %d 行 / %d 字节）。"
            "请把旧内容移到 assistant/HANDOFF-archive.md，只保留当前主线。"
            % (len(lines), len(data), args.max_lines, args.max_bytes)
        )
        sys.stdout.write(json.dumps({"systemMessage": message}, ensure_ascii=False) + "\n")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception:
        raise SystemExit(0)
