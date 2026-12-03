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
from save_mode_memory import INDEX_NAME, LOCAL_FILE, default_memory_dir, frontmatter, index_entries
from save_mode_state import lock, replace_bytes, workspace_root


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--workspace", type=Path)
    parser.add_argument("--memory-dir", type=Path)
    parser.add_argument("--index", type=Path, help="index file (default: <memory-dir>/MEMORY.md)")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--verbose", action="store_true")
    args = parser.parse_args()

    memory_dir = (args.memory_dir or default_memory_dir(workspace_root(args.workspace))).resolve()
    index = (args.index or memory_dir / INDEX_NAME).resolve()
    if not index.is_file():
        print(f"memory-index-sync: index not found: {index}", file=sys.stderr)
        return 0

    with nullcontext() if args.dry_run else lock(index.parent / ".memory-index.lock"):
        index_text = index.read_bytes().decode("utf-8")
        known = {name for _, name, _ in index_entries(index_text)}
        additions: list[str] = []
        skipped: list[str] = []
        for path in sorted(memory_dir.glob("*.md")):
            if (path == index or path.name == INDEX_NAME or path.name.startswith(".") or path.name in known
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
            for line in additions:
                print("ADD " + line)
            print(f"dry-run: {len(additions)} missing, {len(skipped)} skipped")
            return 0

        if not additions:
            if args.verbose:
                print(f"memory-index-sync: no missing entries ({len(skipped)} skipped)", file=sys.stderr)
            return 0

        eol = "\r\n" if "\r\n" in index_text else "\n"
        suffix = "" if index_text.endswith("\n") or not index_text else eol
        new_text = index_text + suffix + eol.join(additions) + eol
        replace_bytes(index, new_text.encode("utf-8"))
        if args.verbose:
            print(
                f"memory-index-sync: appended {len(additions)} entries, skipped {len(skipped)}",
                file=sys.stderr,
            )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
