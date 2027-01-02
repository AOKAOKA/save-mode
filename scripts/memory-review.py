#!/usr/bin/env python3
"""只读检查记忆库，汇总结构错误、陈旧条目、长正文和索引缺漏。"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from save_mode_stdio import ensure_utf8_stdio
ensure_utf8_stdio()
from save_mode_memory import default_memory_dir


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workspace", type=Path, default=Path.cwd())
    parser.add_argument("--memory-dir", type=Path)
    parser.add_argument("--stale-days", type=int, default=90)
    parser.add_argument("--long-chars", type=int, default=3500)
    parser.add_argument("--sync-index", action="store_true", help="只补索引，不修改记忆正文")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()
    workspace = args.workspace.resolve()
    memory = args.memory_dir.resolve() if args.memory_dir else default_memory_dir(workspace)
    lint = subprocess.run([sys.executable, "-I", str(HERE / "memory-lint.py"),
                           "--workspace", str(workspace), "--memory-dir", str(memory), "--strict", "--json"],
                          capture_output=True, text=True, encoding="utf-8", errors="replace")
    try:
        report = json.loads(lint.stdout)
    except ValueError:
        print(lint.stderr or lint.stdout, file=sys.stderr)
        return lint.returncode or 1
    now = dt.datetime.now().timestamp()
    stale, long = [], []
    for path in sorted(memory.glob("*.md")):
        if path.name in {"MEMORY.md", "MEMORY-INDEX.md"} or path.is_symlink():
            continue
        text = path.read_text(encoding="utf-8", errors="replace")
        age = (now - path.stat().st_mtime) / 86400
        if age >= args.stale_days:
            stale.append({"path": str(path), "days": int(age)})
        if len(text) > args.long_chars:
            long.append({"path": str(path), "chars": len(text)})
    result = {
        "memory_dir": str(memory),
        "memory_candidates": [str(p) for p in (workspace / "memory", workspace / "assistant" / "memory")
                              if (p / "MEMORY.md").is_file()],
        "errors": report.get("errors", []),
        "warnings": report.get("warnings", []),
        "advice": report.get("advice", []),
        "stale": stale,
        "long": long,
    }
    if args.sync_index:
        sync = subprocess.run([sys.executable, "-I", str(HERE / "memory-index-sync.py"),
                               "--workspace", str(workspace), "--memory-dir", str(memory)],
                              capture_output=True, text=True, encoding="utf-8", errors="replace")
        result["index_sync"] = {"returncode": sync.returncode, "output": (sync.stdout + sync.stderr).strip()}
    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        print(f"记忆目录：{memory}")
        print(f"结构错误：{len(result['errors'])}；警告：{len(result['warnings'])}；整理建议：{len(result['advice'])}")
        print(f"陈旧条目（≥{args.stale_days} 天）：{len(stale)}；长正文（>{args.long_chars} 字）：{len(long)}")
        for item in result["errors"]:
            print(f"  ERROR {item}")
        for item in stale[:20]:
            print(f"  STALE {item['days']}d {item['path']}")
        for item in long[:20]:
            print(f"  LONG {item['chars']} {item['path']}")
        if "index_sync" in result:
            print(f"索引同步：rc={result['index_sync']['returncode']} {result['index_sync']['output']}")
    return 1 if result["errors"] or ("index_sync" in result and result["index_sync"]["returncode"] != 0) else 0


if __name__ == "__main__":
    raise SystemExit(main())
