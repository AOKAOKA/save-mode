#!/usr/bin/env python3
"""Print a one-line notice about unarchived session captures.

The hook output is injected into the next session's context. Keep it short:
do not print snippets or the whole inbox here.
"""

from __future__ import annotations

import argparse
import datetime
import json
import math
import os
import select
import sys
import time
from pathlib import Path
import sys as _sm_sys, os as _sm_os
_sm_dir = _sm_os.path.dirname(_sm_os.path.abspath(__file__))
if _sm_dir not in _sm_sys.path:
    _sm_sys.path.insert(0, _sm_dir)
from save_mode_stdio import ensure_utf8_stdio
ensure_utf8_stdio()

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
from save_mode_state import read_rows, workspace_root

INBOX_NAME = "session-inbox.jsonl"


def parse_ts(value: object) -> float:
    if value is None or value == "":
        return 0.0
    try:
        number = float(value)
    except (TypeError, ValueError):
        number = None
    if number is not None:
        return number if math.isfinite(number) else 0.0
    text = str(value).strip()
    try:
        return datetime.datetime.fromisoformat(text.replace("Z", "+00:00")).timestamp()
    except (OSError, OverflowError, ValueError):
        return 0.0


def read_hook_payload() -> dict:
    """Read the SessionStart payload without blocking when stdin is empty."""
    try:
        if sys.stdin is None or sys.stdin.isatty():
            return {}
        if os.name == "nt":
            # select() on Windows only works for sockets, not stdin pipes.
            raw = (sys.stdin.buffer.read().decode("utf-8", errors="replace")
                   if hasattr(sys.stdin, "buffer") else sys.stdin.read())
        else:
            ready, _, _ = select.select([sys.stdin], [], [], 0.2)
            if not ready:
                return {}
            raw = (sys.stdin.buffer.read().decode("utf-8", errors="replace")
                   if hasattr(sys.stdin, "buffer") else sys.stdin.read())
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
        oldest_pending = 0.0
        for record in read_rows(inbox):
            if current_sid and str(record.get("session_id") or "") == current_sid:
                continue
            is_pending = False
            if acked_map is not None:
                is_pending = acked_map.get(str(record.get("session_id") or ""), missing) != record.get("ts")
            else:
                is_pending = parse_ts(record.get("ts")) > last_seen
            if is_pending:
                pending += 1
                ts = parse_ts(record.get("ts"))
                if ts > 0 and (oldest_pending == 0.0 or ts < oldest_pending):
                    oldest_pending = ts
    except OSError:
        return 0
    if pending:
        notice = f"有 {pending} 条待查看的会话预览"
        if oldest_pending > 0:
            age_days = int((time.time() - oldest_pending) // 86400)
            if age_days >= 1:
                notice += f"（最早 {age_days} 天前）"
        print(f"{notice}：{inbox}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
