#!/usr/bin/env python3
"""Print a compact current-focus summary and the full handoff path."""

import argparse
import json
import os
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.dont_write_bytecode = True
sys.path.insert(0, str(HERE))
from save_mode_stdio import ensure_utf8_stdio
ensure_utf8_stdio()
from save_mode_state import lock, replace_bytes, workspace_root

BACKUP_WARN_DAYS = 7


def backup_reminder(workspace: Path) -> str:
    """备份超过 BACKUP_WARN_DAYS 天时返回一行提醒；未配置备份或仍新鲜时返回空串。"""
    candidates = []
    env = os.environ.get("SAVE_MODE_BACKUP_DIR")
    if env:
        candidates.append(Path(env))
    try:
        text = (workspace / "assistant" / ".hooks" / "backup-dir").read_text(encoding="utf-8").strip()
        if text:
            candidates.append(Path(text))
    except OSError:
        pass
    candidates.append(workspace / "backups")
    candidates.append(workspace / "backups" / "full")
    latest = None
    for directory in candidates:
        try:
            if not directory.is_dir():
                continue
            files = [p for pattern in ("*.tar.gz", "*.tgz", "*.7z")
                     for p in directory.glob(pattern) if p.is_file()]
        except OSError:
            continue
        for path in files:
            if latest is None or path.stat().st_mtime > latest.stat().st_mtime:
                latest = path
    if latest is None:
        return ""
    age = time.time() - latest.stat().st_mtime
    if age > BACKUP_WARN_DAYS * 86400:
        return (f"[Save Mode] 备份已 {int(age // 86400)} 天未更新（{latest.name}）："
                "可运行 hooks/save-mode-maintenance.py --backup 或你的备份脚本重新生成")
    return ""


def focus_summary(handoff: Path, limit: int = 3) -> list[str]:
    try:
        text = handoff.read_text(encoding="utf-8")
    except OSError:
        return []
    lines = text.splitlines()
    start = next((i for i, line in enumerate(lines) if line.strip().startswith("## 当前焦点")), None)
    if start is None:
        start = next((i for i, line in enumerate(lines) if line.strip().startswith("## 当前主线")), None)
    if start is None:
        return []
    end = next((i for i in range(start + 1, len(lines)) if lines[i].startswith("## ")), len(lines))
    entries = []
    for line in lines[start + 1:end]:
        if line.startswith("- "):
            entry = line[2:].strip()
            if entry:
                entries.append(entry if len(entry) <= 220 else entry[:219] + "…")
        if len(entries) >= limit:
            break
    return entries


def should_show(state, session, source):
    if not isinstance(session, str) or not 0 < len(session) <= 128:
        return True
    with lock(state.with_suffix(".lock")):
        try:
            previous = json.loads(state.read_text(encoding="utf-8"))
        except (FileNotFoundError, ValueError):
            previous = []
        seen = [sid for sid in previous if isinstance(sid, str)] if isinstance(previous, list) else []
        if source == "resume" and session in seen:
            return False
        if not seen or seen[-1] != session:
            recent = [sid for sid in seen if sid != session] + [session]
            replace_bytes(state, json.dumps(recent[-500:]).encode("utf-8") + b"\n")
    return True


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workspace", type=Path)
    parser.add_argument("--handoff", type=Path)
    parser.add_argument("--state-dir", type=Path)
    parser.add_argument("--json-context", action="store_true",
                        help="输出 Claude Code JSON hookSpecificOutput.additionalContext（供 DSH 等只解析 JSON 的钩子桥接使用；默认纯文本不变）")
    args = parser.parse_args()
    try:
        event = json.load(sys.stdin)
        workspace = workspace_root(args.workspace)
        handoff = (args.handoff or workspace / "assistant" / "HANDOFF.md").resolve()
        state_dir = args.state_dir or workspace / "assistant" / ".hooks"
        if handoff.is_file() and should_show(state_dir / "pointer-sessions.json", event.get("session_id"), event.get("source")):
            focus = focus_summary(handoff)
            lines: list[str] = []
            if focus:
                lines.append("[Save Mode] 当前焦点：")
                for entry in focus:
                    lines.append(f"- {entry}")
                lines.append(f"完整交接条：{handoff}（续接时读取）")
            else:
                lines.append(f"[Save Mode] {handoff} — 续接时读取 / Read when resuming work.")
            reminder = backup_reminder(workspace)
            if reminder:
                lines.append(reminder)
            text = "\n".join(lines)
            if args.json_context:
                print(json.dumps({
                    "hookSpecificOutput": {
                        "hookEventName": "SessionStart",
                        "additionalContext": text,
                    }
                }, ensure_ascii=False))
            else:
                print(text)
    except (AttributeError, OSError, RuntimeError, TypeError, ValueError):
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
