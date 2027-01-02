#!/usr/bin/env python3
"""Find keywords in one explicitly selected memory index; never read memory bodies."""

import argparse
import re
import sys
from pathlib import Path as _SMPath
sys.path.insert(0, str(_SMPath(__file__).resolve().parent))
from save_mode_stdio import ensure_utf8_stdio
ensure_utf8_stdio()
import unicodedata
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
from save_mode_memory import INDEX_NAMES, default_memory_dir, index_entries
from save_mode_redact import redact
from save_mode_state import workspace_root

PROJECT_ID = re.compile(r"[a-z0-9][a-z0-9-]{0,63}")
MAX_INDEX_BYTES = 128 * 1024
MAX_BODY_BYTES = 256 * 1024
SNIPPET_CHARS = 160


def normalize(text):
    return unicodedata.normalize("NFKC", text).casefold()


def search(directory, words, limit):
    """Search the hot index and the cold index; one hit per memory file."""
    hits = {}
    for index_name in INDEX_NAMES:
        index = directory / index_name
        if index.is_symlink() or not index.is_file():
            continue
        with index.open("rb") as stream:
            data = stream.read(MAX_INDEX_BYTES + 1)
        if len(data) > MAX_INDEX_BYTES:
            raise ValueError(f"index exceeds {MAX_INDEX_BYTES} bytes; split it: {index}")
        for title, name, summary in index_entries(data.decode("utf-8")):
            headline = normalize(f"{title} {name}")
            line = f"{headline} {normalize(summary)}"
            if not all(word in line for word in words):
                continue
            path = directory / name
            if not path.is_symlink() and path.is_file():
                rank = sum(word in headline for word in words)
                hits[path] = max(hits.get(path, 0), rank)
    return sorted(hits, key=lambda path: (-hits[path], path.name))[:limit]


def search_bodies(directory, words, limit, skip=()):
    """Opt-in body scan: bounded regular .md files, one hit per file with line number."""
    hits = []
    skipped = {path.resolve() for path in skip}
    for path in sorted(directory.glob("*.md")):
        if len(hits) >= limit:
            break
        if path.name in INDEX_NAMES or path.is_symlink() or not path.is_file():
            continue
        if path.resolve() in skipped:
            continue
        try:
            if path.stat().st_size > MAX_BODY_BYTES:
                continue
            text = path.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        if not all(word in normalize(text) for word in words):
            continue
        lineno, snippet = 0, ""
        for number, line in enumerate(text.splitlines(), 1):
            if any(word in normalize(line) for word in words):
                lineno = number
                snippet = " ".join(line.split())
                if len(snippet) > SNIPPET_CHARS:
                    snippet = snippet[:SNIPPET_CHARS] + "…"
                break
        if not lineno:
            lineno, snippet = 1, " ".join(text.split())[:SNIPPET_CHARS]
        hits.append((path, lineno, redact(snippet)))
    return hits


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    scope = parser.add_mutually_exclusive_group(required=True)
    scope.add_argument("--project", help="one lowercase project slug")
    scope.add_argument("--shared", action="store_true", help="the existing workspace memory index")
    parser.add_argument("--workspace", type=Path)
    parser.add_argument("--memory-dir", type=Path, help="override the shared memory directory")
    parser.add_argument("--limit", type=int, choices=range(1, 11), default=5)
    parser.add_argument("--body", action="store_true",
                        help="also scan memory bodies when index hits are fewer than --limit")
    parser.add_argument("keywords", nargs="+")
    args = parser.parse_args()
    words = normalize(" ".join(args.keywords)).split()
    if not words:
        parser.error("enter at least one nonempty keyword")
    workspace = workspace_root(args.workspace)
    if args.project is not None:
        if args.memory_dir or not PROJECT_ID.fullmatch(args.project):
            parser.error("--project expects a lowercase slug and cannot be combined with --memory-dir")
        directory = workspace / "assistant" / "project-memory" / args.project
        if directory.resolve() != directory:
            raise ValueError("project memory must not cross symbolic links")
    else:
        directory = (args.memory_dir or default_memory_dir(workspace)).resolve()
    hits = search(directory, words, args.limit)
    for path in hits:
        print(path)
    if args.body and len(hits) < args.limit:
        for path, lineno, snippet in search_bodies(directory, words, args.limit - len(hits), hits):
            print(f"{path}:{lineno}: {snippet}")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (OSError, RuntimeError, ValueError) as exc:
        print(f"memory-find: {exc}", file=sys.stderr)
        sys.exit(1)
