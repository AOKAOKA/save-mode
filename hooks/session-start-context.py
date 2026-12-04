#!/usr/bin/env python3
"""Print a one-line notice about unarchived session captures.

The hook output is injected into the next session's context. Keep it short:
do not print snippets or the whole inbox here.
"""

from __future__ import annotations

import argparse
import datetime
import json
import select
import sys
from pathlib import Path

WORKSPACE = Path(__file__).resolve().parents[2]
DEFAULT_DATA_DIR = WORKSPACE / "assistant" / ".hooks"
INBOX_NAME = "session-inbox.jsonl"


def parse_ts(value: object) -> float:
    if value is None or value == "":
        return 0.0
    if isinstance(value, (int, float)):
        return float(value)
    text = str(value).strip()
    try:
        return float(text)
    except ValueError:
        pass
    try:
        return datetime.datetime.fromisoformat(text.replace("Z", "+00:00")).timestamp()
    except ValueError:
        return 0.0


def read_hook_payload() -> dict:
    """Read the SessionStart payload without blocking when stdin is empty."""
    try:
        if sys.stdin is None or sys.stdin.isatty():
            return {}
        ready, _, _ = select.select([sys.stdin], [], [], 0.2)
        if not ready:
            return {}
        raw = sys.stdin.read()
        data = json.loads(raw) if raw.strip() else {}
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--data-dir", default=str(DEFAULT_DATA_DIR))
    args = parser.parse_args()
    data_dir = Path(args.data_dir).resolve()
    inbox = data_dir / INBOX_NAME
    if not inbox.is_file():
        return 0
    current_sid = str(read_hook_payload().get("session_id") or "")
    last_seen = 0.0
    marker = data_dir / "last-seen"
    if marker.is_file():
        last_seen = parse_ts(marker.read_text(encoding="utf-8", errors="ignore").strip())
    pending = 0
    for line in inbox.read_text(encoding="utf-8", errors="ignore").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            record = json.loads(line)
        except Exception:
            continue
        if current_sid and str(record.get("session_id") or "") == current_sid:
            continue
        if parse_ts(record.get("ts")) > last_seen:
            pending += 1
    if pending:
        print(
            f"- 有 {pending} 条未归档的会话记录：{inbox}"
            "（处理后可运行 session-ack.py）"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
