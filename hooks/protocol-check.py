#!/usr/bin/env python3
"""Stop 钩子：确保本会话至少 Read / 写回过交接条。

这是「协议无强制力」的兜底：

- 本会话已经 Read 或 Write/Edit 过 HANDOFF：直接放行。
- 否则第一次 Stop 时拦截一次，提示先读交接条；同一会话最多拦截一次，避免循环。
- 结果追加到 assistant/.hooks/protocol/protocol-log.jsonl。
- 任何异常都不阻塞会话退出。

注意：只识别 Read / Write / Edit / MultiEdit / NotebookEdit 工具；
用 Bash 的 cat/sed 读写交接条不会被识别。建议把「读交接条」写进规则，
这个钩子只负责在模型完全没动作时兜底。

环境变量 SAVE_MODE_PROTOCOL_CHECK=0 可临时关闭（测试用）。

用法（在 .claude/settings.json 里）：
    "Stop": [{"hooks": [{
        "type": "command",
        "command": "python3 -I ./hooks/protocol-check.py",
        "timeout": 10
    }]}]
"""

from __future__ import annotations

import argparse
import datetime
import json
import os
import re
import sys
from pathlib import Path

READ_TOOLS = {"Read"}
WRITE_TOOLS = {"Write", "Edit", "MultiEdit", "NotebookEdit"}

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


def safe_sid(value: object) -> str:
    text = str(value or "unknown")
    return re.sub(r"[^A-Za-z0-9_.-]", "_", text)[:128] or "unknown"


def is_tool_result_only(content: object) -> bool:
    if not isinstance(content, list) or not content:
        return False
    return all(
        isinstance(block, dict) and block.get("type") == "tool_result"
        for block in content
    )


def tool_uses(obj: dict):
    message = obj.get("message")
    if not isinstance(message, dict):
        return
    content = message.get("content")
    if not isinstance(content, list):
        return
    for block in content:
        if isinstance(block, dict) and block.get("type") == "tool_use":
            yield str(block.get("name") or ""), block.get("input") or {}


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


def scan(transcript: Path, handoff: Path, cwd: str) -> tuple[bool, bool, int]:
    """返回 (读过, 写过, 最后一条用户消息的行号)。"""
    objects = []
    try:
        with transcript.open(encoding="utf-8", errors="ignore") as handle:
            for line in handle:
                line = line.strip()
                if not line:
                    continue
                try:
                    obj = json.loads(line)
                except Exception:
                    continue
                if isinstance(obj, dict):
                    objects.append(obj)
    except OSError:
        return False, False, -1

    last_user = -1
    for index, obj in enumerate(objects):
        if obj.get("isSidechain"):
            continue
        message = obj.get("message")
        if not isinstance(message, dict) or message.get("role") != "user":
            continue
        if is_tool_result_only(message.get("content")):
            continue
        last_user = index
    start = last_user if last_user >= 0 else 0

    read = False
    write = False
    target = str(handoff)
    for obj in objects[start:]:
        for name, tool_input in tool_uses(obj):
            raw = tool_input.get("file_path") or tool_input.get("path")
            resolved = resolve_path(raw, cwd)
            if resolved != target:
                continue
            if name in READ_TOOLS:
                read = True
            elif name in WRITE_TOOLS:
                write = True
    return read, write, last_user


def log(path: Path, record: dict) -> None:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        line = json.dumps(record, ensure_ascii=False) + "\n"
        with path.open("a", encoding="utf-8") as handle:
            if fcntl is not None:
                fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
            handle.write(line)
            if fcntl is not None:
                fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
    except Exception:
        pass


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--workspace", help="工作区根目录（默认自动查找）")
    parser.add_argument("--handoff", help="交接条路径（默认 <workspace>/assistant/HANDOFF.md）")
    parser.add_argument("--state-dir", help="状态目录（默认 <workspace>/assistant/.hooks）")
    parser.add_argument("--verbose", action="store_true")
    args = parser.parse_args()

    if os.environ.get("SAVE_MODE_PROTOCOL_CHECK", "").lower() in ("0", "off", "false", "no"):
        return 0

    try:
        event = json.load(sys.stdin)
    except Exception:
        event = {}
    if event.get("stop_hook_active"):
        return 0

    transcript = event.get("transcript_path")
    if not transcript or not Path(str(transcript)).is_file():
        return 0

    workspace = Path(args.workspace).resolve() if args.workspace else find_workspace()
    handoff = Path(args.handoff).resolve() if args.handoff else (
        workspace / "assistant" / "HANDOFF.md"
    )
    if not handoff.is_file():
        return 0
    state_root = Path(args.state_dir).resolve() if args.state_dir else (
        workspace / "assistant" / ".hooks"
    )
    state = state_root / "protocol"
    sid = safe_sid(event.get("session_id"))
    ok_marker = state / "ok" / sid
    blocked_marker = state / "blocked" / sid
    log_path = state / "protocol-log.jsonl"
    cwd = str(event.get("cwd") or workspace)

    if ok_marker.exists():
        log(log_path, {"ts": now_iso(), "session_id": sid, "outcome": "ok-cached"})
        return 0

    read, write, last_user = scan(Path(str(transcript)), handoff, cwd)
    base = {
        "ts": now_iso(),
        "session_id": sid,
        "read": read,
        "write": write,
        "last_user_index": last_user,
        "transcript": str(transcript),
        "handoff": str(handoff),
    }

    if read or write:
        try:
            ok_marker.parent.mkdir(parents=True, exist_ok=True)
            ok_marker.write_text(now_iso() + "\n", encoding="utf-8")
            if blocked_marker.exists():
                blocked_marker.unlink()
        except Exception:
            pass
        log(log_path, {**base, "outcome": "ok"})
        return 0

    if blocked_marker.exists():
        log(log_path, {**base, "outcome": "skipped-after-block"})
        return 0

    try:
        blocked_marker.parent.mkdir(parents=True, exist_ok=True)
        blocked_marker.write_text(now_iso() + "\n", encoding="utf-8")
    except Exception:
        pass
    log(log_path, {**base, "outcome": "blocked"})

    reason = (
        "本轮没有读取或写回交接条。请先 Read %s 接上进度；"
        "如果本轮确实没有需要存档的内容，请直接说明后结束。" % handoff
    )
    sys.stdout.write(json.dumps({"decision": "block", "reason": reason}, ensure_ascii=False) + "\n")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception:
        raise SystemExit(0)
