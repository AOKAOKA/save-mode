#!/usr/bin/env python3
"""把索引中超长的描述压短，降低检索索引体积。

默认处理记忆目录下的 `MEMORY-INDEX.md`（不存在时回退到 `MEMORY.md`）。
记忆目录优先取 `<workspace>/memory/`，不存在时回退到 Claude 项目记忆目录
（支持 `CLAUDE_CONFIG_DIR`），可用 `--memory-dir` / `--workspace` 指定。
只改 `- [标题](文件) — 描述` 里的描述部分；优先取「；」第一段，首段超限时
只在首段内按「，」拼接或截断（不会丢掉首段去取后面的短尾段）。

用法：
    python3 -I hooks/memory-index-trim.py --max-chars 140 --dry-run
    python3 -I hooks/memory-index-trim.py --max-chars 140
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path as _SMPath
sys.path.insert(0, str(_SMPath(__file__).resolve().parent))
from save_mode_stdio import ensure_utf8_stdio
ensure_utf8_stdio()
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
from save_mode_memory import COLD_INDEX_NAME, default_memory_dir
from save_mode_state import lock, replace_bytes, workspace_root

LINE_RE = re.compile(r"^(- \[[^\]]+\]\([^)]+\) — )(.*)$")


def default_index(workspace=None, memory_dir=None) -> Path:
    if memory_dir:
        base = Path(memory_dir)
    else:
        base = default_memory_dir(workspace_root(workspace))
    cold = base / COLD_INDEX_NAME
    return cold if cold.is_file() else base / "MEMORY.md"


def trim(line: str, max_chars: int) -> str:
    m = LINE_RE.match(line)
    if not m or len(line) <= max_chars:
        return line
    prefix, desc = m.groups()

    segs = [seg.strip() for seg in re.split(r"[；;]", desc) if seg.strip()]
    first = segs[0] if segs else desc.strip()
    if first and len(prefix) + len(first) <= max_chars:
        return prefix + first

    # 首段超预算时只在首段内截断，绝不拿后面的短尾段顶替丢失主描述。
    out = ""
    for seg in re.split(r"[，,]", first):
        nxt = (out + "，" + seg).strip("，") if out else seg
        if len(prefix) + len(nxt) > max_chars:
            break
        out = nxt
    if out:
        return prefix + out + "…"

    room = max(1, max_chars - len(prefix) - 1)
    return prefix + first[:room].rstrip() + "…"


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--workspace", type=Path)
    parser.add_argument("--memory-dir", type=Path)
    parser.add_argument("--index", help="explicit index file (default: <memory-dir>/MEMORY-INDEX.md or MEMORY.md)")
    parser.add_argument("--max-chars", type=int, default=140)
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()

    raw_path = (Path(args.index).expanduser() if args.index
                else default_index(args.workspace, args.memory_dir))
    if raw_path.is_symlink():
        print(f"拒绝符号链接索引：{raw_path}", file=sys.stderr)
        return 1
    path = raw_path.resolve()
    if not path.is_file():
        print(f"索引不存在：{path}", file=sys.stderr)
        return 1
    if args.dry_run:
        old = path.read_text(encoding="utf-8")
        return _report(path, old, args.max_chars, True)

    with lock(path.parent / ".memory-index.lock"):
        old = path.read_text(encoding="utf-8")
        lines = old.splitlines()
        new_lines = [trim(line, args.max_chars) for line in lines]
        changed = any(a != b for a, b in zip(lines, new_lines))
        if changed:
            eol = "\r\n" if "\r\n" in old else "\n"
            new_text = eol.join(new_lines) + (eol if old.endswith(("\n", "\r")) else "")
            replace_bytes(path, new_text.encode("utf-8"))
    return _report(path, old, args.max_chars, False, new_lines)


def _report(path: Path, old: str, max_chars: int, dry_run: bool, new_lines=None) -> int:
    lines = old.splitlines()
    if new_lines is None:
        new_lines = [trim(line, max_chars) for line in lines]
    changed = sum(1 for a, b in zip(lines, new_lines) if a != b)
    old_bytes = len(old.encode("utf-8"))
    new_text = "\n".join(new_lines) + ("\n" if old.endswith("\n") else "")
    new_bytes = len(new_text.encode("utf-8"))
    print(f"行：{len(lines)}，改动 {changed} 行，{old_bytes} → {new_bytes} 字节（省 {old_bytes - new_bytes}）")
    if dry_run:
        for a, b in zip(lines, new_lines):
            if a != b:
                print(f"  {len(a)}→{len(b)} {b[:160]}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
