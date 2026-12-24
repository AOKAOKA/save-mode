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

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
from save_mode_state import read_rows, workspace_root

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
    except (OSError, OverflowError, ValueError):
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
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workspace", type=Path)
    parser.add_argument("--data-dir", type=Path)
    args = parser.parse_args()
    data_dir = (args.data_dir or workspace_root(args.workspace) / "assistant" / ".hooks").resolve()
    inbox = data_dir / INBOX_NAME
    marker = data_dir / "last-seen"
    try:
        try:
            raw_marker = marker.read_text(encoding="utf-8", errors="replace")
        except FileNotFoundError:
            raw_marker = ""
        acked_map = None
        try:
            data = json.loads(raw_marker.strip())
            if isinstance(data, dict) and isinstance(data.get("acked"), dict):
                acked_map = data["acked"]
        except ValueError:
            pass
        last_seen = parse_ts(raw_marker) if acked_map is None else 0.0
        missing = object()
        current_sid = str(read_hook_payload().get("session_id") or "")
        pending = 0
        for record in read_rows(inbox):
            if current_sid and str(record.get("session_id") or "") == current_sid:
                continue
            if acked_map is not None:
                if acked_map.get(str(record.get("session_id") or ""), missing) != record.get("ts"):
                    pending += 1
            elif parse_ts(record.get("ts")) > last_seen:
                pending += 1
    except OSError:
        return 0
    if pending:
        print(f"有 {pending} 条待查看的会话预览：{inbox}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
