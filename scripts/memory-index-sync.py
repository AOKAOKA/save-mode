#!/usr/bin/env python3
"""Append missing entries to the project memory index.

By default the script is intentionally additive: it never deletes or rewrites
existing index lines (unless --prune / --refresh is explicitly passed). It reads
each memory file's YAML frontmatter and adds a line only when that filename is
not already linked from the index. --refresh updates only the description text
of existing lines from frontmatter description and keeps index titles.

Run with --dry-run to inspect additions without writing.
"""

from __future__ import annotations

import argparse
from contextlib import nullcontext
import sys
from pathlib import Path as _SMPath
sys.path.insert(0, str(_SMPath(__file__).resolve().parent))
from save_mode_stdio import ensure_utf8_stdio
ensure_utf8_stdio()
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
from save_mode_memory import (
    COLD_INDEX_NAME,
    ENTRY,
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
HOT_HEADER = "# 热记忆\n\n"


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--workspace", type=Path)
    parser.add_argument("--memory-dir", type=Path)
    parser.add_argument("--index", type=Path, help="explicit index file (overrides --target)")
    parser.add_argument("--target", choices=("auto", "cold", "hot"), default="auto",
                        help="auto: cold if MEMORY-INDEX.md exists, else hot; cold/hot: force")
    parser.add_argument("--prune", action="store_true", help="remove index lines whose memory file is missing")
    parser.add_argument("--refresh", action="store_true",
                        help="refresh descriptions of existing index lines from frontmatter (keeps index titles)")
    parser.add_argument("--only", action="append", default=[], metavar="FILE.md",
                        help="with --refresh, limit to these memory filenames (repeatable); default is all listed files")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--verbose", action="store_true")
    args = parser.parse_args()

    raw_memory_dir = (args.memory_dir.expanduser() if args.memory_dir
                      else default_memory_dir(workspace_root(args.workspace)))
    if raw_memory_dir.is_symlink():
        print(f"memory-index-sync: 拒绝符号链接记忆目录：{raw_memory_dir}", file=sys.stderr)
        return 1
    memory_dir = raw_memory_dir.resolve()
    for index_name in INDEX_NAMES:
        candidate = memory_dir / index_name
        if candidate.is_symlink():
            print(f"memory-index-sync: 拒绝符号链接索引：{candidate}", file=sys.stderr)
            return 1
    target = args.target
    if target == "auto":
        target = "cold" if (memory_dir / COLD_INDEX_NAME).is_file() else "hot"
    if args.index:
        raw_index = args.index.expanduser()
        if raw_index.is_symlink():
            print(f"memory-index-sync: 拒绝符号链接索引：{raw_index}", file=sys.stderr)
            return 1
        index = raw_index.resolve()
    else:
        index = memory_dir / (INDEX_NAME if target == "hot" else COLD_INDEX_NAME)
    with nullcontext() if args.dry_run else lock(index.parent / ".memory-index.lock", timeout=15):
        # Must check existence INSIDE the lock: another concurrent process may have just created it.
        creating = not index.is_file()
        if creating and args.index:
            print(f"memory-index-sync: index not found: {index}", file=sys.stderr)
            return 1
        if creating:
            index_text = "" if args.dry_run else (COLD_HEADER if target == "cold" else HOT_HEADER)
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
        refreshed: list[str] = []
        refresh_skipped: list[str] = []
        if args.refresh and not creating:
            only = set(args.only)
            desc_cache: dict[str, str] = {}
            kept_lines = []
            for raw_line in index_text.splitlines(keepends=True):
                body_line = raw_line.rstrip("\r\n")
                eol_part = raw_line[len(body_line):]
                m = ENTRY.fullmatch(body_line)
                entries = list(index_entries(body_line))
                if not m or not entries:
                    kept_lines.append(raw_line)
                    continue
                _, name, old_desc = entries[0]
                if only and name not in only:
                    kept_lines.append(raw_line)
                    continue
                fpath = memory_dir / name
                if name not in desc_cache:
                    if fpath.is_file() and not fpath.is_symlink():
                        with fpath.open("rb") as stream:
                            fields = frontmatter(stream.read(65536).decode("utf-8", errors="ignore"))
                        desc_cache[name] = (fields.get("description") or "").strip()
                    else:
                        desc_cache[name] = ""
                new_desc = desc_cache[name]
                if not new_desc and (memory_dir / name).is_file():
                    refresh_skipped.append(name)
                if new_desc and old_desc != new_desc:
                    head = body_line[:m.start(3)]
                    kept_lines.append(f"{head} — {new_desc}{eol_part or ''}")
                    refreshed.append(name)
                else:
                    kept_lines.append(raw_line)
            if refreshed:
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
            for name in refreshed:
                print("REFRESH " + name)
            for line in additions:
                print("ADD " + line)
            print(f"dry-run: {len(additions)} missing, {len(skipped)} skipped"
                  + (f", {len(dropped)} to prune" if dropped else "")
                  + (f", {len(refreshed)} to refresh" if refreshed else ""))
            return 0

        if not additions and not dropped and not refreshed and not creating:
            if args.verbose:
                print(f"memory-index-sync: no changes ({len(skipped)} skipped)", file=sys.stderr)
            return 0

        eol = "\r\n" if "\r\n" in index_text else "\n"
        suffix = "" if index_text.endswith("\n") or not index_text else eol
        new_text = index_text + suffix + eol.join(additions) + (eol if additions else "")
        replace_bytes(index, new_text.encode("utf-8"))
        if args.verbose:
            verb = "created" if creating else "updated" if (dropped or refreshed) else "appended"
            print(
                f"memory-index-sync: {verb} {len(additions)} entries, refreshed {len(refreshed)}, "
                f"pruned {len(dropped)}, skipped {len(skipped)}",
                file=sys.stderr,
            )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
