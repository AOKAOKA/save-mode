#!/usr/bin/env python3
"""把交接条里超过 N 天的「最近决定」「最近踩过的坑」条目移入归档。

只移动带 `- YYYY-MM-DD` 前缀的条目；通过 handoff-store 的版本校验保存，
冲突时退出 3，不覆盖其他会话的修改。

用法：
    python3 -I hooks/handoff-archive.py --days 7 --dry-run
    python3 -I hooks/handoff-archive.py --days 7
"""

from __future__ import annotations

import argparse
import calendar
import datetime as dt
import importlib.util
import os
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from save_mode_state import lock, replace_bytes, workspace_root  # noqa: E402

spec = importlib.util.spec_from_file_location("handoff_store", HERE / "handoff-store.py")
handoff_store = importlib.util.module_from_spec(spec)
spec.loader.exec_module(handoff_store)

DATE_RE = re.compile(r"^- (\d{4})-(\d{2})-(\d{2})(?:[ ：]|$)")
SECTIONS = {"最近决定", "最近踩过的坑"}


def cutoff(days: int) -> dt.date:
    return dt.date.today() - dt.timedelta(days=days)


def parse_date(line: str) -> dt.date | None:
    m = DATE_RE.match(line)
    if not m:
        return None
    try:
        return dt.date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
    except ValueError:
        return None


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--workspace", default=str(workspace_root()))
    parser.add_argument("--days", type=int, default=7)
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()

    workspace = Path(args.workspace).resolve()
    path = (workspace / "assistant" / "HANDOFF.md").resolve()
    archive = path.parent / "HANDOFF-archive.md"
    backups = path.parent / ".hooks" / "handoff-store" / path.name
    limit = cutoff(args.days)

    with lock(backups / ".lock", timeout=5):
        rev, data = handoff_store.snapshot(path)
        if data is None:
            print(f"交接条不存在：{path}", file=sys.stderr)
            return 1
        text = data.decode("utf-8")
        lines = text.splitlines()
        section = ""
        moved: list[str] = []
        kept: list[str] = []
        for line in lines:
            if line.startswith("## "):
                section = line[3:].strip()
            if section in SECTIONS:
                d = parse_date(line)
                if d is not None and d < limit:
                    moved.append(line)
                    continue
            kept.append(line)

        # 合并连续空行
        cleaned: list[str] = []
        for line in kept:
            if line == "" and cleaned and cleaned[-1] == "":
                continue
            cleaned.append(line)

        if not moved:
            print(f"没有超过 {args.days} 天的条目（截止 {limit}）")
            return 0
        if args.dry_run:
            print(f"将归档 {len(moved)} 条（截止 {limit}）：")
            for line in moved:
                print("  " + line[:160])
            return 0

        block = "\n## %s 自动归档（超过 %d 天）\n\n" % (dt.date.today().isoformat(), args.days)
        block += "\n".join(moved) + "\n"
        old_archive = archive.read_text(encoding="utf-8") if archive.is_file() else ""
        new_archive = old_archive.rstrip("\n") + "\n" + block
        tmp = archive.with_name(archive.name + f".tmp-{os.getpid()}")
        tmp.write_text(new_archive, encoding="utf-8")

        try:
            receipt = handoff_store.store(path, backups, rev, "\n".join(cleaned).encode("utf-8") + b"\n")
        except handoff_store.Conflict:
            tmp.unlink(missing_ok=True)
            print("交接条已被其他会话修改，未归档；请重试。", file=sys.stderr)
            return 3
        except Exception as exc:
            tmp.unlink(missing_ok=True)
            print(f"保存失败：{exc}", file=sys.stderr)
            return 1

        replace_bytes(archive, new_archive.encode("utf-8"), durable=True)
        tmp.unlink(missing_ok=True)
        print(f"已归档 {len(moved)} 条到 {archive}")
        print(f"交接条：{receipt.get('result')} {receipt.get('revision', '')[:24]}")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except KeyboardInterrupt:
        raise SystemExit(130)
