#!/usr/bin/env python3
"""Mark session inbox previews as reviewed.

Default: write a JSON map of session_id -> preview ts into assistant/.hooks/last-seen
so late-finishing sessions (whose reply timestamp is older than the ack time) are not
permanently skipped, and a later reply in the same session shows up as pending again.

Legacy: --ts <ISO/epoch> (without --session) still writes a plain timestamp marker.
"""

from __future__ import annotations

import argparse
import datetime
import json
import sys
from pathlib import Path
import sys as _sm_sys, os as _sm_os
_sm_dir = _sm_os.path.dirname(_sm_os.path.abspath(__file__))
if _sm_dir not in _sm_sys.path:
    _sm_sys.path.insert(0, _sm_dir)
from save_mode_stdio import ensure_utf8_stdio
ensure_utf8_stdio()

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
from save_mode_state import lock, read_rows, replace_bytes, workspace_root

INBOX_NAME = "session-inbox.jsonl"
MAX_ACKED = 1000


def _valid_ts(value: str) -> bool:
    text = value.strip()
    if not text:
        return False
    try:
        float(text)
        return True
    except ValueError:
        pass
    try:
        datetime.datetime.fromisoformat(text.replace("Z", "+00:00"))
        return True
    except (OSError, OverflowError, ValueError):
        return False


def _load_acked(marker: Path) -> dict:
    try:
        data = json.loads(marker.read_text(encoding="utf-8", errors="replace"))
    except (OSError, ValueError):
        return {}
    if isinstance(data, dict) and isinstance(data.get("acked"), dict):
        return {str(k): v for k, v in data["acked"].items() if isinstance(v, str)}
    return {}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workspace", type=Path)
    parser.add_argument("--data-dir", type=Path)
    parser.add_argument("--ts", help="ISO timestamp or epoch seconds (legacy whole-inbox marker; with --session acks only that session)")
    parser.add_argument("--session", help="only acknowledge previews of this session id")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--verbose", action="store_true")
    args = parser.parse_args()

    data_dir = (args.data_dir or workspace_root(args.workspace) / "assistant" / ".hooks").resolve()
    marker = data_dir / "last-seen"
    inbox = data_dir / INBOX_NAME

    if args.ts is not None and not _valid_ts(args.ts):
        print(f"session-ack: 无效的时间戳：{args.ts!r}（请用 ISO 时间或 epoch 秒）", file=sys.stderr)
        return 1

    # Legacy plain-timestamp mode (kept for scripts/tests that pass --ts explicitly).
    if args.ts is not None and not args.session:
        value = args.ts.strip()
        if args.dry_run:
            print(f"would write {marker}: {value}")
            return 0
        try:
            with lock(data_dir / ".inbox.lock"):
                replace_bytes(marker, (value + "\n").encode("utf-8"))
            if args.verbose:
                print(f"acknowledged (legacy timestamp): {marker} <- {value}")
        except OSError as exc:
            print(f"session-ack: {exc}", file=sys.stderr)
            return 1
        return 0

    try:
        with lock(data_dir / ".inbox.lock"):
            rows = read_rows(inbox)
            updates = {}
            for row in rows:
                sid, ts = row.get("session_id"), row.get("ts")
                if isinstance(sid, str) and sid and isinstance(ts, str) and ts:
                    if args.session and sid != args.session:
                        continue
                    updates[sid] = args.ts.strip() if args.ts is not None else ts
            if args.session and args.session not in updates:
                print(f"session-ack: 收件箱中没有会话 {args.session} 的预览，未写入", file=sys.stderr)
                return 1

            acked = _load_acked(marker)
            acked.update(updates)
            if len(acked) > MAX_ACKED:
                acked = dict(list(acked.items())[-MAX_ACKED:])
            now = datetime.datetime.now().astimezone().isoformat()
            payload = json.dumps({"version": 2, "acked": acked, "updated_at": now}, ensure_ascii=False) + "\n"
            if args.dry_run:
                print(f"would write {marker} (v2 map, {len(updates)} updated / {len(acked)} total): {len(updates)} sessions")
                return 0
            replace_bytes(marker, payload.encode("utf-8"))
        if args.verbose:
            print(f"acknowledged {len(updates)} session preview(s): {marker} (acked={len(acked)})")
    except (OSError, TimeoutError) as exc:
        print(f"session-ack: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
