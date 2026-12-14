#!/usr/bin/env python3
"""把冷索引中超长的描述压短，降低检索索引体积。

默认处理 `MEMORY-INDEX.md`（不存在时回退到 `MEMORY.md`）。只改
`- [标题](文件) — 描述` 里的描述部分；优先按「；」取第一段，其次按「，」
拼接到上限。详细内容仍在各记忆文件正文里。

用法：
    python3 -I hooks/memory-index-trim.py --max-chars 140 --dry-run
    python3 -I hooks/memory-index-trim.py --max-chars 140
"""

from __future__ import annotations

import argparse
import os
import re
import sys
from pathlib import Path

LINE_RE = re.compile(r"^(- \[[^\]]+\]\([^)]+\) — )(.*)$")


def default_index() -> Path:
    root = Path(__file__).resolve().parents[1]
    slug = str(root).replace("/", "-").replace(".", "-")
    base = Path.home() / ".claude" / "projects" / slug / "memory"
    cold = base / "MEMORY-INDEX.md"
    return cold if cold.is_file() else base / "MEMORY.md"


def trim(line: str, max_chars: int) -> str:
    m = LINE_RE.match(line)
    if not m or len(line) <= max_chars:
        return line
    prefix, desc = m.groups()

    for seg in re.split(r"[；;]", desc):
        cand = seg.strip()
        if cand and len(prefix) + len(cand) <= max_chars:
            return prefix + cand

    out = ""
    for seg in re.split(r"[，,]", desc):
        nxt = (out + "，" + seg).strip("，") if out else seg
        if len(prefix) + len(nxt) > max_chars:
            break
        out = nxt
    if out:
        return prefix + out + "…"

    room = max(1, max_chars - len(prefix) - 1)
    return prefix + desc[:room].rstrip() + "…"


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--index", default=str(default_index()))
    parser.add_argument("--max-chars", type=int, default=140)
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()

    path = Path(args.index)
    if not path.is_file():
        print(f"索引不存在：{path}", file=sys.stderr)
        return 1
    old = path.read_text(encoding="utf-8")
    lines = old.splitlines()
    new_lines = [trim(line, args.max_chars) for line in lines]
    changed = sum(1 for a, b in zip(lines, new_lines) if a != b)
    old_bytes = len(old.encode("utf-8"))
    new_text = "\n".join(new_lines) + ("\n" if old.endswith("\n") else "")
    new_bytes = len(new_text.encode("utf-8"))
    print(f"行：{len(lines)}，改动 {changed} 行，{old_bytes} → {new_bytes} 字节（省 {old_bytes - new_bytes}）")
    if args.dry_run:
        for a, b in zip(lines, new_lines):
            if a != b:
                print(f"  {len(a)}→{len(b)} {b[:160]}")
        return 0
    if changed:
        tmp = path.with_name(path.name + f".tmp-{os.getpid()}")
        tmp.write_text(new_text, encoding="utf-8")
        os.replace(tmp, path)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
