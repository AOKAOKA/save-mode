#!/usr/bin/env python3
"""把交接条里超过 N 天的条目移入归档。

默认只移动「最近决定」「最近踩过的坑」里带 `- YYYY-MM-DD` 前缀的条目；
加 `--include-mainline` 时，也会归档「当前主线」中标题带完整
`YYYY-MM-DD`（或加 `--allow-short-date` 时带 `MM-DD`，如
`- **项目（12-23 10:00，…）**：…`）且超过 `--mainline-days` 的条目，
连同其缩进子条目一起移动。

`--max-bytes` 开启时，若常规归档后仍超过目标，会按文件从上到下继续
从「最近决定」「最近踩过的坑」「当前主线」移动整块条目（无论有无日期），
直到估算结果满足目标字节数且不超过 store 的 120 行约束。

通过 handoff-store 的版本校验保存，冲突时退出 3，不覆盖其他会话的修改。
先原子写归档文件，再更新交接条；更新失败时回滚归档文件。

用法：
    python3 -I hooks/handoff-archive.py --days 7 --dry-run
    python3 -I hooks/handoff-archive.py --days 7
    python3 -I hooks/handoff-archive.py --days 7 --include-mainline --dry-run
    python3 -I hooks/handoff-archive.py --days 7 --include-mainline --max-bytes 11500
"""

from __future__ import annotations

import argparse
import datetime as dt
import importlib.util
import re
import sys
from pathlib import Path
import sys as _sm_sys, os as _sm_os
_sm_dir = _sm_os.path.dirname(_sm_os.path.abspath(__file__))
if _sm_dir not in _sm_sys.path:
    _sm_sys.path.insert(0, _sm_dir)
from save_mode_stdio import ensure_utf8_stdio
ensure_utf8_stdio()

HERE = Path(__file__).resolve().parent
sys.dont_write_bytecode = True
sys.path.insert(0, str(HERE))
from save_mode_state import lock, replace_bytes, workspace_root  # noqa: E402

spec = importlib.util.spec_from_file_location("handoff_store", HERE / "handoff-store.py")
handoff_store = importlib.util.module_from_spec(spec)
spec.loader.exec_module(handoff_store)

DATE_RE = re.compile(r"^- (\d{4})-(\d{2})-(\d{2})(?:[ ：]|$)")
SECTIONS = {"最近决定", "最近踩过的坑"}
MAINLINE_SECTION = "当前主线"
ARCHIVE_SECTIONS = SECTIONS | {MAINLINE_SECTION}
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


def parse_mainline_date(line: str, today: dt.date | None = None,
                        allow_short: bool = False) -> dt.date | None:
    """解析「当前主线」条目标题里的日期。

    无年份的 `MM-DD` 默认不推断；只有 `allow_short=True` 时才按原逻辑
    以今天为基准推断（不晚于今天）。
    """
    if not line.startswith("- "):
        return None
    today = today or dt.date.today()
    m = MAINLINE_DATE_RE.search(_title_region(line))
    if not m:
        return None
    try:
        if m.group(1):
            return dt.date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
        if not allow_short:
            return None
        value = dt.date(today.year, int(m.group(2)), int(m.group(3)))
        if value > today + dt.timedelta(days=1):
            value = value.replace(year=today.year - 1)
        return value
    except ValueError:
        return None


def _mainline_block_end(lines: list[str], start: int) -> int:
    """返回一个条目（含缩进子行）结束后的下一行下标。"""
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


def _collapse(lines: list[str]) -> list[str]:
    """合并连续空行。"""
    cleaned: list[str] = []
    for line in lines:
        if line == "" and cleaned and cleaned[-1] == "":
            continue
        cleaned.append(line)
    return cleaned


def _estimate(cleaned: list[str]) -> tuple[int, int]:
    final = "\n".join(cleaned) + "\n"
    return len(final.encode("utf-8")), len(final.splitlines())


def _candidates(lines: list[str]) -> list[tuple[int, int]]:
    """按文件顺序列出三个归档小节里的顶层条目块（含缩进子行）。"""
    candidates: list[tuple[int, int]] = []
    section = ""
    index = 0
    while index < len(lines):
        line = lines[index]
        if line.startswith("## "):
            section = line[3:].strip()
        if section in ARCHIVE_SECTIONS and line.startswith("- "):
            end = _mainline_block_end(lines, index)
            candidates.append((index, end))
            index = end
            continue
        index += 1
    return candidates


FINISHED_RE = re.compile(r"已终止|已完成|收官|已结束|已归档")


def _section_at(lines: list[str], start: int) -> str:
    index = start
    while index >= 0:
        if lines[index].startswith("## "):
            return lines[index][3:].strip()
        index -= 1
    return ""


def _move_priority(lines: list[str], start: int, end: int, today: dt.date):
    """Order for --max-bytes: finished/old dated entries first, active mainline last."""
    section = _section_at(lines, start)
    title = lines[start]
    block = "\n".join(lines[start:end])
    size = len(block.encode("utf-8"))
    if section in SECTIONS:
        date = parse_date(title)
    else:
        date = parse_mainline_date(title, today, allow_short=True)
    age = (today - date).days if date else None
    if FINISHED_RE.search(title):
        tier = 0
    # 主线条目（未标已终止）始终最后搬：日期再旧也是「活跃主线」，不能抢在无日期旧决定前面
    elif section != MAINLINE_SECTION and age is not None and age >= 7:
        tier = 1
    elif section != MAINLINE_SECTION:
        tier = 2
    else:
        tier = 3
    ordinal = date.toordinal() if date else 10**9
    return (tier, ordinal if tier in (1, 3) else 0, -size, start)


def _rollback_archive(archive: Path, old_archive: str, existed: bool) -> None:
    try:
        if existed:
            replace_bytes(archive, old_archive.encode("utf-8"), durable=True)
        else:
            archive.unlink(missing_ok=True)
    except Exception as exc:
        print(f"回滚归档文件失败：{exc}；归档文件中可能多出重复条目，请检查 {archive}",
              file=sys.stderr)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--workspace", default=str(workspace_root()))
    parser.add_argument("--days", type=int, default=7)
    parser.add_argument("--include-mainline", action="store_true",
                        help="also archive dated entries in 当前主线")
    parser.add_argument("--mainline-days", type=int, default=14,
                        help="cutoff days for 当前主线 entries (with --include-mainline; default 14)")
    parser.add_argument("--allow-short-date", action="store_true",
                        help="allow MM-DD entries without a year in 当前主线 to be inferred")
    parser.add_argument("--max-bytes", type=int, default=0,
                        help="archive extra whole entries in the three sections until size fits (0 disables)")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()

    workspace = Path(args.workspace).resolve()
    handoff_path = workspace / "assistant" / "HANDOFF.md"
    if handoff_path.is_symlink():
        print(f"交接条是符号链接，拒绝处理：{handoff_path}", file=sys.stderr)
        return 1
    path = handoff_path.parent.resolve() / handoff_path.name
    if path.is_symlink():
        print(f"交接条是符号链接，拒绝处理：{path}", file=sys.stderr)
        return 1
    archive = path.parent / "HANDOFF-archive.md"
    if archive.is_symlink():
        print(f"归档文件是符号链接，拒绝处理：{archive}", file=sys.stderr)
        return 1
    if archive.exists() and not archive.is_file():
        print(f"归档路径不是普通文件：{archive}", file=sys.stderr)
        return 1

    backups = path.parent / ".hooks" / "handoff-store" / path.name
    limit = cutoff(args.days)
    mainline_limit = cutoff(args.mainline_days)
    today = dt.date.today()

    with lock(backups / ".lock", timeout=5):
        rev, data = handoff_store.snapshot(path)
        if data is None:
            print(f"交接条不存在：{path}", file=sys.stderr)
            return 1
        try:
            text = data.decode("utf-8")
        except UnicodeDecodeError as exc:
            print(f"交接条不是有效 UTF-8：{exc}", file=sys.stderr)
            return 1
        lines = text.splitlines()
        candidates = _candidates(lines)
        selected: set[int] = set()
        moved_items: list[tuple[int, str]] = []

        for start, end in candidates:
            section = ""
            header_index = start
            while header_index >= 0:
                if lines[header_index].startswith("## "):
                    section = lines[header_index][3:].strip()
                    break
                header_index -= 1
            expired = False
            if section in SECTIONS:
                d = parse_date(lines[start])
                expired = d is not None and d < limit
            elif args.include_mainline and section == MAINLINE_SECTION:
                d = parse_mainline_date(lines[start], today, allow_short=args.allow_short_date)
                expired = d is not None and d < mainline_limit
            if expired:
                selected.update(range(start, end))
                moved_items.append((start, "\n".join(lines[start:end])))

        def kept_lines() -> list[str]:
            return _collapse([line for i, line in enumerate(lines) if i not in selected])

        if args.max_bytes > 0:
            target_bytes = min(args.max_bytes, handoff_store.MAX_BYTES)
            cleaned = kept_lines()
            size_bytes, size_lines = _estimate(cleaned)
            if size_bytes > target_bytes or size_lines > handoff_store.MAX_LINES:
                ordered = sorted(candidates, key=lambda item: _move_priority(lines, item[0], item[1], today))
                for start, end in ordered:
                    if start in selected:
                        continue
                    cleaned = kept_lines()
                    size_bytes, size_lines = _estimate(cleaned)
                    if size_bytes <= target_bytes and size_lines <= handoff_store.MAX_LINES:
                        break
                    selected.update(range(start, end))
                    moved_items.append((start, "\n".join(lines[start:end])))
                size_bytes, size_lines = _estimate(kept_lines())
                if size_bytes > target_bytes or size_lines > handoff_store.MAX_LINES:
                    print(
                        f"警告：已尽量归档，但仍超过目标（{size_bytes} 字节 / {size_lines} 行，"
                        f"目标 ≤ {target_bytes} 字节 / {handoff_store.MAX_LINES} 行），请手工精简交接条。",
                        file=sys.stderr,
                    )

        moved_items.sort(key=lambda item: item[0])
        moved = [block for _, block in moved_items]
        cleaned = kept_lines()

        if not moved:
            if args.max_bytes > 0:
                print("没有可归档的条目")
            else:
                print(f"没有超过 {args.days} 天的条目（截止 {limit}）")
            return 0
        if args.dry_run:
            print(f"将归档 {len(moved)} 条（截止 {limit}）：")
            for item in moved:
                print("  " + item.splitlines()[0][:160])
            return 0

        old_archive_exists = archive.is_file()
        try:
            old_archive = archive.read_text(encoding="utf-8") if old_archive_exists else ""
        except (OSError, UnicodeDecodeError) as exc:
            print(f"读取归档文件失败：{exc}", file=sys.stderr)
            return 1

        block = "\n## %s 自动归档（超过 %d 天）\n\n" % (dt.date.today().isoformat(), args.days)
        block += "\n".join(moved) + "\n"
        new_archive = old_archive.rstrip("\n") + "\n" + block
        final_bytes = ("\n".join(cleaned) + "\n").encode("utf-8")

        try:
            replace_bytes(archive, new_archive.encode("utf-8"), durable=True)
        except Exception as exc:
            print(f"写入归档文件失败：{exc}", file=sys.stderr)
            return 1

        try:
            receipt = handoff_store.store(path, backups, rev, final_bytes)
        except handoff_store.Conflict:
            _rollback_archive(archive, old_archive, old_archive_exists)
            print("交接条已被其他会话修改，未归档；请重试。", file=sys.stderr)
            return 3
        except Exception as exc:
            _rollback_archive(archive, old_archive, old_archive_exists)
            print(f"保存失败（交接条校验或写入错误）：{exc}", file=sys.stderr)
            return 1

        print(f"已归档 {len(moved)} 条到 {archive}")
        print(f"交接条：{receipt.get('result')} {receipt.get('revision', '')[:24]}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
