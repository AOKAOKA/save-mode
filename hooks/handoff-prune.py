#!/usr/bin/env python3
"""保留 handoff-store 最近 N 个版本，删除更旧的备份。

只处理目标目录下的 *.md 文件；按 mtime 从新到旧排序，保留 --keep 个。
默认目录：<workspace>/assistant/.hooks/handoff-store/HANDOFF.md

用法：
    python3 -I hooks/handoff-prune.py --dry-run
    python3 -I hooks/handoff-prune.py --keep 50
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path


def default_dir() -> Path:
    return Path(__file__).resolve().parents[1] / "assistant" / ".hooks" / "handoff-store" / "HANDOFF.md"


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--dir", help="备份目录（默认 <workspace>/assistant/.hooks/handoff-store/HANDOFF.md）")
    parser.add_argument("--keep", type=int, default=50, help="保留最近多少个版本（默认 50）")
    parser.add_argument("--dry-run", action="store_true", help="只显示将删除的文件")
    parser.add_argument("--verbose", action="store_true")
    args = parser.parse_args()

    root = Path(args.dir).resolve() if args.dir else default_dir()
    if not root.is_dir():
        print(f"目录不存在：{root}")
        return 0

    files = sorted(
        (p for p in root.glob("*.md") if p.is_file()),
        key=lambda p: p.stat().st_mtime,
        reverse=True,
    )
    keep = max(0, args.keep)
    old = files[keep:]
    freed = sum(p.stat().st_size for p in old)

    if args.verbose or args.dry_run:
        print(f"目录：{root}")
        print(f"版本：{len(files)}，保留 {min(keep, len(files))}，待删 {len(old)}，约 {freed} 字节")

    for p in old:
        if args.dry_run:
            print(f"[dry-run] 删除 {p.name} ({p.stat().st_size} B)")
        else:
            try:
                p.unlink()
            except OSError as exc:
                print(f"删除失败 {p.name}: {exc}", file=sys.stderr)

    if not args.dry_run and old:
        print(f"已删除 {len(old)} 个旧版本，释放约 {freed} 字节")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
