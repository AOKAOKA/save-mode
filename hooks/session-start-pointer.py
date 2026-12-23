#!/usr/bin/env python3
"""Print one handoff pointer, without injecting the file or choosing a project."""

import argparse
import json
import os
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.dont_write_bytecode = True
sys.path.insert(0, str(HERE))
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
    for directory in candidates:
        try:
            if not directory.is_dir():
                continue
            files = [p for pattern in ("*.tar.gz", "*.tgz")
                     for p in directory.glob(pattern) if p.is_file()]
        except OSError:
            continue
        if not files:
            continue
        latest = max(files, key=lambda p: p.stat().st_mtime)
        age = time.time() - latest.stat().st_mtime
        if age > BACKUP_WARN_DAYS * 86400:
            return (f"[Save Mode] 备份已 {int(age // 86400)} 天未更新（{latest.name}）："
                    "可运行 hooks/save-mode-maintenance.py --backup 重新生成")
        return ""
    return ""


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
    args = parser.parse_args()
    try:
        event = json.load(sys.stdin)
        workspace = workspace_root(args.workspace)
        handoff = (args.handoff or workspace / "assistant" / "HANDOFF.md").resolve()
        state_dir = args.state_dir or workspace / "assistant" / ".hooks"
        if handoff.is_file() and should_show(state_dir / "pointer-sessions.json", event.get("session_id"), event.get("source")):
            print(f"[Save Mode] {handoff} — 续接时读取 / Read when resuming work.")
            reminder = backup_reminder(workspace)
            if reminder:
                print(reminder)
    except (AttributeError, OSError, RuntimeError, TypeError, ValueError):
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
