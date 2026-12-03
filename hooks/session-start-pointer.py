#!/usr/bin/env python3
"""Print one handoff pointer, without injecting the file or choosing a project."""

import argparse
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.dont_write_bytecode = True
sys.path.insert(0, str(HERE))
from save_mode_state import lock, replace_bytes, workspace_root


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
    except (AttributeError, OSError, RuntimeError, TypeError, ValueError):
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
