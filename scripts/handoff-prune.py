#!/usr/bin/env python3
"""保留 handoff-store 最近 N 个版本，删除更旧的备份。

只处理目标目录下符合 store 版本命名（REVISION）的普通非 symlink 文件；
按 mtime 从新到旧排序，保留 --keep 个。实际遍历与删除在 handoff-store
同一把备份锁内执行；--dry-run 只读遍历，不加写锁。
默认目录：<workspace>/assistant/.hooks/handoff-store/HANDOFF.md

用法：
    python3 -I hooks/handoff-prune.py --dry-run
    python3 -I hooks/handoff-prune.py --keep 50
"""

from __future__ import annotations

import argparse
import re
import stat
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
from save_mode_state import lock  # noqa: E402

REVISION = re.compile(r"[0-9a-f]{64}-[0-9a-f]{24}")


def default_dir() -> Path:
    return Path(__file__).resolve().parents[1] / "assistant" / ".hooks" / "handoff-store" / "HANDOFF.md"


def version_files(root: Path):
    rows = []
    for path in root.glob("*.md"):
        try:
            if path.is_symlink() or not path.is_file():
                continue
            if not REVISION.fullmatch(path.stem):
                continue
            info = path.stat()
            if not stat.S_ISREG(info.st_mode):
                continue
            rows.append((info.st_mtime, path, info.st_size))
        except FileNotFoundError:
            continue
    rows.sort(key=lambda item: item[0], reverse=True)
    return rows


def prune(root: Path, args) -> int:
    files = version_files(root)
    keep = max(0, args.keep)
    old = files[keep:]
    freed = sum(size for _, _, size in old)

    if args.verbose or args.dry_run:
        print(f"目录：{root}")
        print(f"版本：{len(files)}，保留 {min(keep, len(files))}，待删 {len(old)}，约 {freed} 字节")

    deleted = 0
    freed_actual = 0
    for _, path, size in old:
        if args.dry_run:
            print(f"[dry-run] 删除 {path.name} ({size} B)")
            continue
        try:
            path.unlink()
            deleted += 1
            freed_actual += size
        except FileNotFoundError:
            continue
        except OSError as exc:
            print(f"删除失败 {path.name}: {exc}", file=sys.stderr)

    if not args.dry_run and deleted:
        print(f"已删除 {deleted} 个旧版本，释放约 {freed_actual} 字节")
    return 0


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
    if args.dry_run:
        return prune(root, args)
    with lock(root / ".lock", timeout=5):
        return prune(root, args)


if __name__ == "__main__":
    raise SystemExit(main())
