#!/usr/bin/env python3
"""把交接条里超过 N 天的条目移入归档。

默认只移动「最近决定」「最近踩过的坑」里带 `- YYYY-MM-DD` 前缀的条目；
加 `--include-mainline` 时，也会归档「当前主线」中标题带日期
（`YYYY-MM-DD` 或 `MM-DD`，如 `- **项目（12-23 10:00，…）**：…`）且超过
`--mainline-days` 的条目，连同其缩进子条目一起移动。
通过 handoff-store 的版本校验保存，冲突时退出 3，不覆盖其他会话的修改。

用法：
    python3 -I hooks/handoff-archive.py --days 7 --dry-run
    python3 -I hooks/handoff-archive.py --days 7
    python3 -I hooks/handoff-archive.py --days 7 --include-mainline --dry-run
"""

from __future__ import annotations

import argparse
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
MAINLINE_SECTION = "当前主线"
# 标题里的日期：全角/半角括号开头，YYYY-MM-DD 或 MM-DD；`12-21→12-22` 取起始日。
MAINLINE_DATE_RE = re.compile(
    r"[（(](?:(\d{4})-)?(\d{1,2})-(\d{1,2})"
    r"(?:[→~至到\-–](\d{1,2})-(\d{1,2}))?"
    r"(?=[ ，,；;）)])"
)
_BOLD_RE = re.compile(r"\*\*(.+?)\*\*")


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


def _title_region(line: str) -> str:
    """摘出条目标题区域（优先第一个 **…**，否则取到第一个全角冒号前）。"""
    m = _BOLD_RE.search(line)
    if m:
        return m.group(1)
    head = line[:120]
    return head.split("：", 1)[0]


def parse_mainline_date(line: str, today: dt.date | None = None) -> dt.date | None:
    """解析「当前主线」条目标题里的日期；没写年份时按今天推断（不晚于今天）。"""
    if not line.startswith("- "):
        return None
    today = today or dt.date.today()
    m = MAINLINE_DATE_RE.search(_title_region(line))
    if not m:
        return None
    try:
        if m.group(1):
            return dt.date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
        value = dt.date(today.year, int(m.group(2)), int(m.group(3)))
        if value > today + dt.timedelta(days=1):
            value = value.replace(year=today.year - 1)
        return value
    except ValueError:
        return None


def _mainline_block_end(lines: list[str], start: int) -> int:
    """返回主线条目（含缩进子行）结束后的下一行下标。"""
    end = start + 1
    while end < len(lines):
        line = lines[end]
        if line.startswith((" ", "\t")):
            end += 1
            continue
        if line == "" and end + 1 < len(lines) and lines[end + 1].startswith((" ", "\t")):
            end += 1
            continue
        break
    # 去掉块尾空行，不把它们算进条目
    while end > start + 1 and lines[end - 1].strip() == "":
        end -= 1
    return end


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--workspace", default=str(workspace_root()))
    parser.add_argument("--days", type=int, default=7)
    parser.add_argument("--include-mainline", action="store_true",
                        help="also archive dated entries in 当前主线")
    parser.add_argument("--mainline-days", type=int, default=14,
                        help="cutoff days for 当前主线 entries (with --include-mainline; default 14)")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()

    workspace = Path(args.workspace).resolve()
    path = (workspace / "assistant" / "HANDOFF.md").resolve()
    archive = path.parent / "HANDOFF-archive.md"
    backups = path.parent / ".hooks" / "handoff-store" / path.name
    limit = cutoff(args.days)
    mainline_limit = cutoff(args.mainline_days)
    today = dt.date.today()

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
        index = 0
        while index < len(lines):
            line = lines[index]
            if line.startswith("## "):
                section = line[3:].strip()
            if section in SECTIONS:
                d = parse_date(line)
                if d is not None and d < limit:
                    moved.append(line)
                    index += 1
                    continue
            if args.include_mainline and section == MAINLINE_SECTION:
                d = parse_mainline_date(line, today)
                if d is not None and d < mainline_limit:
                    end = _mainline_block_end(lines, index)
                    moved.append("\n".join(lines[index:end]))
                    index = end
                    continue
            kept.append(line)
            index += 1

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
            for item in moved:
                print("  " + item.splitlines()[0][:160])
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
    raise SystemExit(main())
