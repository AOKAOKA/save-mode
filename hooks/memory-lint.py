#!/usr/bin/env python3
"""Check a flat memory index without changing it. --strict fails on structural errors only."""

import argparse
import json
import sys
import time
from collections import Counter
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
from save_mode_memory import INDEX_NAME, LOCAL_FILE, default_memory_dir, frontmatter, index_entries
from save_mode_state import workspace_root


def lint(memory_dir, index, *, max_index_lines, max_line_chars, stale_days):
    errors, warnings = [], []
    try:
        lines = index.read_text(encoding="utf-8").splitlines()
    except (OSError, UnicodeError):
        lines = []
        errors.append(f"无法读取索引：{index}")

    targets = Counter(name for _, name, _ in index_entries("\n".join(lines)))
    files = {p.name for p in memory_dir.glob("*.md") if p != index and p.name != INDEX_NAME
             and not p.name.startswith(".") and p.is_file() and not p.is_symlink()}
    invalid_names = sorted(name for name in files if not LOCAL_FILE.fullmatch(name))
    missing = sorted(targets.keys() - files)
    unindexed = sorted(files - targets.keys() - set(invalid_names))
    duplicates = sorted(name for name, count in targets.items() if count > 1)
    missing_frontmatter, unreadable, stale = [], [], []
    cutoff = time.time() - stale_days * 86400
    for name in sorted(files):
        path = memory_dir / name
        try:
            # The index metadata belongs at the top, not in the memory body.
            with path.open("rb") as stream:
                fields = frontmatter(stream.read(8192).decode("utf-8", errors="ignore"))
            mtime = path.stat().st_mtime
        except OSError:
            unreadable.append(name)
            continue
        if not fields.get("name") or not fields.get("description"):
            missing_frontmatter.append(name)
        if stale_days > 0 and mtime < cutoff:
            stale.append(name)

    long_lines = [n for n, line in enumerate(lines, 1) if max_line_chars > 0 and len(line) > max_line_chars]
    too_many_lines = 0 < max_index_lines < len(lines)
    for label, names in (
        ("索引指向缺失或非普通文件", missing), ("文件未进索引", unindexed), ("索引重复", duplicates),
        ("不支持的记忆文件名", invalid_names), ("frontmatter 缺 name/description", missing_frontmatter),
        ("无法读取记忆", unreadable),
    ):
        if names:
            errors.append(f"{label}：{'、'.join(names[:8])}")
    if long_lines:
        warnings.append(f"索引行超过 {max_line_chars} 字符：第 {'、'.join(map(str, long_lines[:8]))} 行")
    if too_many_lines:
        warnings.append(f"索引超过 {max_index_lines} 行：当前 {len(lines)} 行")
    if stale:
        warnings.append(f"超过 {stale_days} 天未更新：{'、'.join(stale[:8])}")
    return dict(index=str(index), memory_dir=str(memory_dir), files=len(files), index_lines=len(lines),
                missing=missing, unindexed=unindexed, duplicates=duplicates, missing_frontmatter=missing_frontmatter,
                unreadable=unreadable, long_lines=long_lines, too_many_lines=too_many_lines, stale=stale,
                errors=errors, warnings=warnings)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workspace", type=Path)
    parser.add_argument("--memory-dir", type=Path)
    parser.add_argument("--index", type=Path)
    parser.add_argument("--max-index-lines", type=int, default=200, help="advisory; zero disables")
    parser.add_argument("--max-line-chars", type=int, default=200, help="advisory; zero disables")
    parser.add_argument("--stale-days", type=int, default=180, help="advisory; zero disables")
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--strict", action="store_true")
    parser.add_argument("--verbose", action="store_true")
    args = parser.parse_args()
    memory_dir = (args.memory_dir or default_memory_dir(workspace_root(args.workspace))).resolve()
    index = args.index.resolve() if args.index else memory_dir / INDEX_NAME
    result = lint(memory_dir, index, max_index_lines=args.max_index_lines,
                  max_line_chars=args.max_line_chars, stale_days=args.stale_days)
    errors, warnings = result["errors"], result["warnings"]
    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    elif errors or warnings or args.verbose:
        print(f"记忆巡检：{result['files']} 个文件，{result['index_lines']} 行索引，"
              f"{len(errors)} 项错误，{len(warnings)} 项建议")
        if args.verbose:
            for level, items in (("错误", errors), ("建议", warnings)):
                for item in items:
                    print(f"- {level}：{item}")
    return int(args.strict and bool(errors))


if __name__ == "__main__":
    sys.exit(main())
