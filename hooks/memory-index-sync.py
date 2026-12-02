#!/usr/bin/env python3
"""Append missing entries to the project memory index.

The script is intentionally additive: it never deletes, reorders or rewrites
existing index lines. It reads each memory file's YAML frontmatter and adds a
line only when that filename is not already linked from MEMORY.md.

Run with --dry-run to inspect additions without writing.
"""

from __future__ import annotations

import argparse
import contextlib
import os
import re
import sys
from pathlib import Path

WORKSPACE = Path(__file__).resolve().parents[2]
PROJECT_SLUG = str(WORKSPACE).replace("/", "-").replace(".", "-")
DEFAULT_MEMORY_DIR = Path.home() / ".claude" / "projects" / PROJECT_SLUG / "memory"
INDEX_NAME = "MEMORY.md"

try:
    import fcntl
except ImportError:  # pragma: no cover
    fcntl = None


def parse_frontmatter(text: str) -> dict[str, str]:
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        return {}
    values: dict[str, str] = {}
    for line in lines[1:]:
        if line.strip() == "---":
            break
        if ":" not in line:
            continue
        key, value = line.split(":", 1)
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        if key:
            values[key] = value
    return values


def existing_targets(index_text: str) -> set[str]:
    targets: set[str] = set()
    for match in re.finditer(r"\]\(([^)]+)\)", index_text):
        target = match.group(1).split("#", 1)[0].strip()
        targets.add(Path(target).name)
    return targets


@contextlib.contextmanager
def locked(path: Path):
    if fcntl is None:
        yield
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a+", encoding="utf-8") as handle:
        fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--memory-dir", default=str(DEFAULT_MEMORY_DIR))
    parser.add_argument("--index", help="index file (default: <memory-dir>/MEMORY.md)")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--verbose", action="store_true")
    args = parser.parse_args()

    memory_dir = Path(args.memory_dir).resolve()
    index = Path(args.index).resolve() if args.index else memory_dir / INDEX_NAME
    if not memory_dir.is_dir():
        print(f"memory-index-sync: memory dir not found: {memory_dir}", file=sys.stderr)
        return 0
    if not index.is_file():
        print(f"memory-index-sync: index not found: {index}", file=sys.stderr)
        return 0

    with locked(memory_dir / ".memory-index.lock"):
        index_text = index.read_text(encoding="utf-8")
        known = existing_targets(index_text)
        additions: list[str] = []
        skipped: list[str] = []
        for path in sorted(memory_dir.glob("*.md")):
            if path.name == INDEX_NAME or path.name.startswith("."):
                continue
            if path.name in known:
                continue
            frontmatter = parse_frontmatter(path.read_text(encoding="utf-8", errors="ignore"))
            name = frontmatter.get("name", "").strip() or path.stem
            description = frontmatter.get("description", "").strip()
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

        suffix = "" if index_text.endswith("\n") or not index_text else "\n"
        new_text = index_text + suffix + "\n".join(additions) + "\n"
        tmp = index.with_name(index.name + ".tmp")
        tmp.write_text(new_text, encoding="utf-8")
        os.replace(tmp, index)
        if args.verbose:
            print(
                f"memory-index-sync: appended {len(additions)} entries, skipped {len(skipped)}",
                file=sys.stderr,
            )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
