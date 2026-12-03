#!/usr/bin/env python3
"""记忆库巡检：索引与文件双向核对，检查重复、缺字段、超长和过期。

只读，不修改任何文件。默认输出一行摘要；--json 输出明细。
--strict 时发现问题返回 1，便于放进 CI。

用法：
    python3 -I hooks/memory-lint.py --memory-dir ~/.claude/projects/<slug>/memory
    python3 -I hooks/memory-lint.py --json --strict
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import time
from pathlib import Path

INDEX_NAME = "MEMORY.md"
LINK_RE = re.compile(r"\]\(([^)]+)\)")


def find_workspace() -> Path:
    candidates = [Path.cwd(), *Path(__file__).resolve().parents]
    for path in candidates:
        if (path / "assistant" / "HANDOFF.md").is_file() or (path / ".claude").is_dir():
            return path
    return Path.cwd()


def default_memory_dir(workspace: Path) -> Path:
    slug = str(workspace).replace("/", "-").replace(".", "-")
    return Path.home() / ".claude" / "projects" / slug / "memory"


def parse_frontmatter(text: str) -> dict:
    meta = {}
    if not text.startswith("---\n"):
        return meta
    end = text.find("\n---\n", 4)
    if end < 0:
        return meta
    for line in text[4:end].splitlines():
        if ":" in line:
            key, value = line.split(":", 1)
            meta[key.strip()] = value.strip().strip('"').strip("'")
    return meta


def link_targets(index_text: str) -> list[str]:
    return [
        Path(m.group(1).split("#", 1)[0].strip()).name
        for m in LINK_RE.finditer(index_text)
    ]


def lint(memory_dir: Path, index: Path | None = None, *,
         max_index_lines: int = 200, max_line_chars: int = 200,
         stale_days: int = 180) -> dict:
    memory_dir = Path(memory_dir)
    index = Path(index) if index else memory_dir / INDEX_NAME
    errors: list[str] = []
    warnings: list[str] = []

    try:
        index_text = index.read_text(encoding="utf-8")
    except OSError:
        index_text = ""
        errors.append("索引不存在：%s" % index)

    lines = index_text.splitlines()
    targets = link_targets(index_text)
    target_set = set(targets)
    files = sorted(
        p.name for p in memory_dir.glob("*.md")
        if p.is_file() and p.name != INDEX_NAME
    ) if memory_dir.is_dir() else []
    file_set = set(files)

    missing = sorted(target_set - file_set)
    unindexed = sorted(file_set - target_set)
    duplicates = sorted({name for name in targets if targets.count(name) > 1})

    missing_frontmatter = []
    stale = []
    now = time.time()
    for name in files:
        path = memory_dir / name
        try:
            text = path.read_text(encoding="utf-8")
        except OSError:
            continue
        meta = parse_frontmatter(text)
        if not meta.get("name") or not meta.get("description"):
            missing_frontmatter.append(name)
        if stale_days > 0:
            try:
                if now - path.stat().st_mtime > stale_days * 86400:
                    stale.append(name)
            except OSError:
                pass

    long_lines = [i + 1 for i, line in enumerate(lines) if len(line) > max_line_chars]
    too_many_lines = len(lines) > max_index_lines if max_index_lines > 0 else False

    if missing:
        errors.append("索引指向缺失文件：%s" % "、".join(missing[:8]))
    if unindexed:
        errors.append("文件未进索引：%s" % "、".join(unindexed[:8]))
    if duplicates:
        errors.append("索引重复：%s" % "、".join(duplicates[:8]))
    if missing_frontmatter:
        errors.append("frontmatter 缺 name/description：%s" % "、".join(missing_frontmatter[:8]))
    if too_many_lines:
        errors.append("索引超过 %d 行：当前 %d 行" % (max_index_lines, len(lines)))
    if long_lines:
        errors.append("索引行超过 %d 字符：第 %s 行" % (max_line_chars, "、".join(map(str, long_lines[:8]))))
    if stale:
        warnings.append("超过 %d 天未更新：%s" % (stale_days, "、".join(stale[:8])))

    return {
        "index": str(index),
        "memory_dir": str(memory_dir),
        "files": len(files),
        "index_lines": len(lines),
        "missing": missing,
        "unindexed": unindexed,
        "duplicates": duplicates,
        "missing_frontmatter": missing_frontmatter,
        "long_lines": long_lines,
        "too_many_lines": too_many_lines,
        "stale": stale,
        "errors": errors,
        "warnings": warnings,
    }


def summary(result: dict) -> str:
    if not result["errors"] and not result["warnings"]:
        return "记忆巡检：OK（%d 个文件，索引 %d 行）" % (
            result["files"], result["index_lines"])
    parts = [
        "文件 %d" % result["files"],
        "索引 %d 行" % result["index_lines"],
        "缺失 %d" % len(result["missing"]),
        "未索引 %d" % len(result["unindexed"]),
        "重复 %d" % len(result["duplicates"]),
        "缺字段 %d" % len(result["missing_frontmatter"]),
        "超长行 %d" % len(result["long_lines"]),
        "过期 %d" % len(result["stale"]),
    ]
    return "记忆巡检：" + "，".join(parts)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--workspace", help="工作区根目录（默认自动查找）")
    parser.add_argument("--memory-dir", help="记忆目录（默认按工作区推导）")
    parser.add_argument("--index", help="索引文件（默认 <memory-dir>/MEMORY.md）")
    parser.add_argument("--max-index-lines", type=int, default=200)
    parser.add_argument("--max-line-chars", type=int, default=200)
    parser.add_argument("--stale-days", type=int, default=180)
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--strict", action="store_true")
    parser.add_argument("--verbose", action="store_true")
    args = parser.parse_args()

    workspace = Path(args.workspace).resolve() if args.workspace else find_workspace()
    memory_dir = Path(args.memory_dir) if args.memory_dir else default_memory_dir(workspace)
    result = lint(
        memory_dir, Path(args.index) if args.index else None,
        max_index_lines=args.max_index_lines,
        max_line_chars=args.max_line_chars,
        stale_days=args.stale_days,
    )

    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        if result["errors"] or result["warnings"] or args.verbose:
            print(summary(result))
        if args.verbose:
            for item in result["errors"]:
                print("- " + item)
            for item in result["warnings"]:
                print("- " + item)

    if args.strict and result["errors"]:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
