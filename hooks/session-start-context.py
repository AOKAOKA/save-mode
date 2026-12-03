#!/usr/bin/env python3
"""Print a one-line notice about unarchived session captures.

The hook output is injected into the next session's context. Keep it short:
do not print snippets or the whole inbox here.
"""

from __future__ import annotations

import argparse
import datetime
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
            last_seen = parse_ts(marker.read_text(encoding="utf-8", errors="replace"))
        except FileNotFoundError:
            last_seen = 0.0
        pending = sum(parse_ts(record.get("ts")) > last_seen for record in read_rows(inbox))
    except OSError:
        return 0
    if pending:
        print(f"有 {pending} 条待查看的会话预览：{inbox}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
