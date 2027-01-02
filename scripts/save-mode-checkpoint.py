#!/usr/bin/env python3
"""一键存档：更新 HANDOFF 时间、最近存档摘要并版本化保存。"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import re
import subprocess
import sys
from pathlib import Path as _SMPath
sys.path.insert(0, str(_SMPath(__file__).resolve().parent))
from save_mode_stdio import ensure_utf8_stdio
ensure_utf8_stdio()
from pathlib import Path

HERE = Path(__file__).resolve().parent
STORE = HERE / "handoff-store.py"
MAX_RECENT = 5


def run(args: list[str]) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, "-I", str(STORE), *args], capture_output=True, text=True,
                          encoding="utf-8", errors="replace")


def split_receipt(output: str) -> tuple[dict, str]:
    header, _, body = output.partition("\n")
    return json.loads(header), body


def update_recent(text: str, entry: str) -> str:
    lines = text.splitlines()
    start = next((i for i, line in enumerate(lines) if line.strip() == "## 最近存档"), None)
    if start is None:
        insert_at = next((i for i, line in enumerate(lines) if line.strip().startswith("## ")), len(lines))
        block = ["## 最近存档", "", entry, ""]
        return "\n".join(lines[:insert_at] + block + lines[insert_at:]) + "\n"
    end = next((i for i in range(start + 1, len(lines)) if lines[i].startswith("## ")), len(lines))
    previous = [line for line in lines[start + 1:end] if line.strip().startswith("- ")]
    block = ["## 最近存档", "", entry, *previous[:MAX_RECENT - 1], ""]
    return "\n".join(lines[:start] + block + lines[end:]) + "\n"


def main() -> int:
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--summary", required=True, help="一句话结论/下一步")
    parser.add_argument("--workspace", type=Path)
    args = parser.parse_args()
    workspace_args = ["--workspace", str(args.workspace)] if args.workspace else []
    read = run([*workspace_args, "read"])
    if read.returncode != 0:
        print(read.stderr or read.stdout, file=sys.stderr)
        return read.returncode
    receipt, text = split_receipt(read.stdout)
    if receipt.get("result") != "read" or not text.strip():
        print("HANDOFF 不存在或为空", file=sys.stderr)
        return 1
    now = dt.datetime.now().astimezone()
    text, replacements = re.subn(r"最后更新：[^\n]*", f"最后更新：{now:%Y-%m-%d %H:%M}", text, count=1)
    if replacements == 0:
        lines = text.splitlines()
        lines.insert(1 if lines else 0, f"最后更新：{now:%Y-%m-%d %H:%M}")
        text = "\n".join(lines) + "\n"
    summary = " ".join(args.summary.strip().split())
    if not summary:
        print("摘要不能为空", file=sys.stderr)
        return 1
    text = update_recent(text, f"- {now:%Y-%m-%d %H:%M} {summary}")
    workspace = args.workspace.resolve() if args.workspace else HERE.parent
    draft = workspace / "assistant" / ".hooks" / "checkpoint-draft.md"
    draft.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    draft.write_text(text, encoding="utf-8")
    os.chmod(draft, 0o600)
    saved = run([*workspace_args, "save", "--expect", receipt["revision"], "--from", str(draft)])
    if saved.returncode != 0:
        print(saved.stderr or saved.stdout, file=sys.stderr)
        return saved.returncode
    print(saved.stdout.splitlines()[0])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
