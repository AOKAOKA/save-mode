#!/usr/bin/env python3
"""Mark the current session inbox as reviewed.

Writes assistant/.hooks/last-seen with an ISO timestamp. The next
SessionStart notice only counts records newer than that marker.
"""

from __future__ import annotations

import argparse
import datetime
import os
import sys
from pathlib import Path

WORKSPACE = Path(__file__).resolve().parents[2]
DEFAULT_DATA_DIR = WORKSPACE / "assistant" / ".hooks"


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--data-dir", default=str(DEFAULT_DATA_DIR))
    parser.add_argument("--ts", help="ISO timestamp or epoch seconds (default: now)")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--verbose", action="store_true")
    args = parser.parse_args()

    if args.ts:
        value = args.ts.strip()
    else:
        value = datetime.datetime.now().astimezone().isoformat(timespec="seconds")

    data_dir = Path(args.data_dir).resolve()
    marker = data_dir / "last-seen"
    if args.dry_run:
        print(f"would write {marker}: {value}")
        return 0
    try:
        data_dir.mkdir(parents=True, exist_ok=True)
        tmp = marker.with_name(marker.name + ".tmp")
        tmp.write_text(value + "\n", encoding="utf-8")
        os.replace(tmp, marker)
        if args.verbose:
            print(f"acknowledged: {marker} <- {value}")
    except Exception as exc:
        print(f"session-ack: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
