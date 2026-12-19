#!/usr/bin/env python3
"""Append missing entries to the project memory index.

The script is intentionally additive: it never deletes, reorders or rewrites
existing index lines. It reads each memory file's YAML frontmatter and adds a
line only when that filename is not already linked from MEMORY.md.

Run with --dry-run to inspect additions without writing.
"""

from __future__ import annotations

import argparse
from contextlib import nullcontext
import sys
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
from save_mode_memory import (
    COLD_INDEX_NAME,
    INDEX_NAME,
    INDEX_NAMES,
    LOCAL_FILE,
    default_memory_dir,
    frontmatter,
    index_entries,
)
from save_mode_state import lock, replace_bytes, workspace_root

COLD_HEADER = (
    "# 记忆冷索引（不自动注入）\n\n"
    "> `MEMORY.md` 只保留热记忆；这里保留其余条目。\n"
    "> 检索：`python3 -I hooks/memory-find.py --shared <关键词>`。\n\n"
)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--workspace", type=Path)
    parser.add_argument("--memory-dir", type=Path)
    parser.add_argument("--index", type=Path, help="explicit index file (overrides --target)")
    parser.add_argument("--target", choices=("auto", "cold", "hot"), default="auto",
                        help="auto: cold if MEMORY-INDEX.md exists, else hot; cold/hot: force")
    parser.add_argument("--prune", action="store_true", help="remove index lines whose memory file is missing")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--verbose", action="store_true")
    args = parser.parse_args()

    memory_dir = (args.memory_dir or default_memory_dir(workspace_root(args.workspace))).resolve()
    target = args.target
    if target == "auto":
        target = "cold" if (memory_dir / COLD_INDEX_NAME).is_file() else "hot"
    if args.index:
        index = args.index.resolve()
    else:
        index = (memory_dir / (INDEX_NAME if target == "hot" else COLD_INDEX_NAME)).resolve()
    creating = not index.is_file()
    if creating and (args.index or target == "hot"):
        print(f"memory-index-sync: index not found: {index}", file=sys.stderr)
        return 1

    with nullcontext() if args.dry_run else lock(index.parent / ".memory-index.lock"):
        if creating:
            index_text = "" if args.dry_run else COLD_HEADER
        else:
            index_text = index.read_bytes().decode("utf-8")
        dropped: list[str] = []
        if args.prune:
            kept_lines = []
            for line in index_text.splitlines(keepends=True):
                entries = list(index_entries(line))
                if entries and any(not (memory_dir / name).is_file() for _, name, _ in entries):
                    dropped.append(line.rstrip("\r\n"))
                else:
                    kept_lines.append(line)
            if dropped:
                index_text = "".join(kept_lines)
        known = set()
        for index_name in INDEX_NAMES:
            path = memory_dir / index_name
            if path.is_file():
                known.update(name for _, name, _ in index_entries(path.read_bytes().decode("utf-8")))
        if index.name not in INDEX_NAMES and index.is_file():
            known.update(name for _, name, _ in index_entries(index_text))
        additions: list[str] = []
        skipped: list[str] = []
        for path in sorted(memory_dir.glob("*.md")):
            if (path == index or path.name in INDEX_NAMES or path.name.startswith(".") or path.name in known
                    or not LOCAL_FILE.fullmatch(path.name) or path.is_symlink() or not path.is_file()):
                continue
            with path.open("rb") as stream:
                fields = frontmatter(stream.read(8192).decode("utf-8", errors="ignore"))
            name = (fields.get("name") or path.stem).replace("[", "［").replace("]", "］")
            description = fields.get("description")
            if not description:
                skipped.append(path.name)
                continue
            additions.append(f"- [{name}]({path.name}) — {description}")

        if args.dry_run:
            for line in dropped:
                print("DROP " + line)
            for line in additions:
                print("ADD " + line)
            print(f"dry-run: {len(additions)} missing, {len(skipped)} skipped"
                  + (f", {len(dropped)} to prune" if dropped else ""))
            return 0

        if not additions and not dropped and not creating:
            if args.verbose:
                print(f"memory-index-sync: no missing entries ({len(skipped)} skipped)", file=sys.stderr)
            return 0

        eol = "\r\n" if "\r\n" in index_text else "\n"
        suffix = "" if index_text.endswith("\n") or not index_text else eol
        new_text = index_text + suffix + eol.join(additions) + (eol if additions else "")
        replace_bytes(index, new_text.encode("utf-8"))
        if args.verbose:
            verb = "created" if creating else "updated" if dropped else "appended"
            print(
                f"memory-index-sync: {verb} {len(additions)} entries, pruned {len(dropped)}, "
                f"skipped {len(skipped)}",
                file=sys.stderr,
            )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
