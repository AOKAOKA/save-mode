#!/usr/bin/env python3
"""Mark the current session inbox as reviewed.

Writes assistant/.hooks/last-seen with an ISO timestamp. The next
SessionStart notice only counts records newer than that marker.
"""

from __future__ import annotations

import argparse
import datetime
import sys
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
from save_mode_state import lock, replace_bytes, workspace_root


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workspace", type=Path)
    parser.add_argument("--data-dir", type=Path)
    parser.add_argument("--ts", help="ISO timestamp or epoch seconds (default: now)")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--verbose", action="store_true")
    args = parser.parse_args()

    value = args.ts.strip() if args.ts else datetime.datetime.now().astimezone().isoformat()
    data_dir = (args.data_dir or workspace_root(args.workspace) / "assistant" / ".hooks").resolve()
    marker = data_dir / "last-seen"
    if args.dry_run:
        print(f"would write {marker}: {value}")
        return 0
    try:
        with lock(data_dir / ".inbox.lock"):
            replace_bytes(marker, (value + "\n").encode("utf-8"))
        if args.verbose:
            print(f"acknowledged: {marker} <- {value}")
    except OSError as exc:
        print(f"session-ack: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
