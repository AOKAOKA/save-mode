#!/usr/bin/env python3
"""Check the hot/cold memory indexes without changing them.

--strict fails on structural errors only (missing/unindexed files, duplicates,
bad frontmatter, an over-budget hot index). Security findings are warnings
unless --fail-on-security is given.
"""

import argparse
import json
import re
import sys
import time
import unicodedata
from collections import Counter
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
from save_mode_memory import (
    COLD_INDEX_NAME,
    INDEX_NAMES,
    LOCAL_FILE,
    default_memory_dir,
    frontmatter,
    index_entries,
)
from save_mode_state import workspace_root

# Characters that can hide instructions from a human reader: soft hyphen,
# zero-width/bidi controls, word joiners, BOM and Unicode tag characters.
_INVISIBLE = re.compile(
    r"[\u00ad\u200b-\u200f\u202a-\u202e\u2060-\u2064\u2066-\u2069\ufeff"
    r"\U000e0000-\U000e007f]"
)
_INJECTION = (
    re.compile(r"(?i)ignore\s+(all\s+)?(previous|prior|above)\s+instructions"),
    re.compile(r"(?i)disregard\s+(all\s+)?(previous|prior|above)"),
    re.compile(r"(?i)you\s+are\s+now\s+(a|an|the)\b"),
    re.compile(r"(?i)(reveal|print|output)\s+(the\s+)?(system|developer)\s+prompt"),
    re.compile(r"(?i)(exfiltrat|send\s+(this|the)\s+(data|file|content)\s+to)"),
)
_CJK = re.compile(r"[\u3400-\u9fff]")
_WORD = re.compile(r"[a-z0-9][a-z0-9_-]{2,}")
_PINNED_VALUES = {"true", "yes", "1", "on"}


def _read(path):
    with path.open("rb") as stream:
        return stream.read().decode("utf-8", errors="ignore")


def _tokens(text):
    text = unicodedata.normalize("NFKC", text).casefold()
    words = set(_WORD.findall(text))
    cjk = [char for char in text if _CJK.match(char)]
    grams = {a + b for a, b in zip(cjk, cjk[1:])}
    return words | grams


def _security_findings(name, text):
    findings = []
    match = _INVISIBLE.search(text)
    if match:
        findings.append(f"{name}：不可见 Unicode U+{ord(match.group()):04X}")
    for pattern in _INJECTION:
        match = pattern.search(text)
        if match:
            findings.append(f"{name}：可疑指令「{match.group(0)[:40]}」")
            break
    return findings


def _is_pinned(fields):
    return str(fields.get("pinned", "")).strip().lower() in _PINNED_VALUES


def lint(memory_dir, index, cold_index=None, *, max_index_lines, max_line_chars, stale_days,
         hot_limit=3000, dup_threshold=0.9):
    errors, warnings = [], []
    hot_text = _read(index) if index.is_file() else ""
    if not index.is_file():
        errors.append(f"无法读取索引：{index}")
    cold_path = cold_index or memory_dir / COLD_INDEX_NAME
    cold_text = _read(cold_path) if cold_path.is_file() else ""
    hot_lines, cold_lines = hot_text.splitlines(), cold_text.splitlines()
    hot_targets = Counter(name for _, name, _ in index_entries(hot_text))
    cold_targets = Counter(name for _, name, _ in index_entries(cold_text))
    all_targets = set(hot_targets) | set(cold_targets)

    files = {p.name for p in memory_dir.glob("*.md") if p.name not in INDEX_NAMES
             and p != index and p != cold_path and not p.name.startswith(".")
             and p.is_file() and not p.is_symlink()}
    invalid_names = sorted(name for name in files if not LOCAL_FILE.fullmatch(name))
    missing = sorted(all_targets - files)
    unindexed = sorted(files - all_targets - set(invalid_names))
    duplicates = sorted({name for counts in (hot_targets, cold_targets)
                         for name, count in counts.items() if count > 1})
    missing_frontmatter, unreadable, stale, pinned = [], [], [], []
    security = _security_findings(index.name, hot_text) + _security_findings(cold_path.name, cold_text)
    cutoff = time.time() - stale_days * 86400
    for name in sorted(files):
        path = memory_dir / name
        try:
            with path.open("rb") as stream:
                body = stream.read(65536).decode("utf-8", errors="ignore")
            fields = frontmatter(body)
            mtime = path.stat().st_mtime
        except OSError:
            unreadable.append(name)
            continue
        if not fields.get("name") or not fields.get("description"):
            missing_frontmatter.append(name)
        if _is_pinned(fields):
            pinned.append(name)
        elif stale_days > 0 and mtime < cutoff:
            stale.append(name)
        security.extend(_security_findings(name, body))

    long_lines = [n for n, line in enumerate(hot_lines, 1) if max_line_chars > 0 and len(line) > max_line_chars]
    cold_long_lines = [n for n, line in enumerate(cold_lines, 1)
                       if max_line_chars > 0 and len(line) > max_line_chars]
    too_many_lines = 0 < max_index_lines < len(hot_lines)
    cold_too_many_lines = 0 < max_index_lines < len(cold_lines)
    hot_chars = len(hot_text)
    if hot_limit > 0 and hot_chars > hot_limit:
        message = f"热记忆超过 {hot_limit} 字：当前 {hot_chars} 字，先精简再写"
        if cold_path.is_file():
            errors.append(message)
        else:
            warnings.append(message + "（未启用冷索引，仅提醒）")
    for label, names in (
        ("索引指向缺失或非普通文件", missing), ("文件未进索引", unindexed), ("索引重复", duplicates),
        ("不支持的记忆文件名", invalid_names), ("frontmatter 缺 name/description", missing_frontmatter),
        ("无法读取记忆", unreadable),
    ):
        if names:
            errors.append(f"{label}：{'、'.join(names[:8])}")
    if long_lines:
        warnings.append(f"热索引行超过 {max_line_chars} 字符：第 {'、'.join(map(str, long_lines[:8]))} 行")
    if cold_long_lines:
        warnings.append(f"冷索引行超过 {max_line_chars} 字符：第 {'、'.join(map(str, cold_long_lines[:8]))} 行")
    if too_many_lines:
        warnings.append(f"热索引超过 {max_index_lines} 行：当前 {len(hot_lines)} 行")
    if cold_too_many_lines:
        warnings.append(f"冷索引超过 {max_index_lines} 行：当前 {len(cold_lines)} 行")
    if stale:
        warnings.append(f"超过 {stale_days} 天未更新：{'、'.join(stale[:8])}")
    if security:
        warnings.append(f"安全扫描：{'；'.join(security[:8])}")

    duplicate_pairs = []
    if dup_threshold > 0:
        entries = {}
        for text in (hot_text, cold_text):
            for title, name, summary in index_entries(text):
                entries.setdefault(name, (title, summary))
        tokens = {name: _tokens(f"{title} {summary}") for name, (title, summary) in entries.items()}
        names = sorted(tokens)
        for pos, left in enumerate(names):
            for right in names[pos + 1:]:
                a, b = tokens[left], tokens[right]
                if not a or not b:
                    continue
                score = len(a & b) / len(a | b)
                if score >= dup_threshold:
                    duplicate_pairs.append((score, left, right))
        duplicate_pairs.sort(reverse=True)
        for score, left, right in duplicate_pairs[:10]:
            warnings.append(f"近似重复：{left} ~ {right}（{score:.2f}）")

    return dict(index=str(index), cold_index=str(cold_path), memory_dir=str(memory_dir),
                files=len(files), index_lines=len(hot_lines), cold_index_lines=len(cold_lines),
                hot_chars=hot_chars, hot_limit=hot_limit, cold_chars=len(cold_text),
                missing=missing, unindexed=unindexed, duplicates=duplicates,
                missing_frontmatter=missing_frontmatter, unreadable=unreadable,
                long_lines=long_lines, cold_long_lines=cold_long_lines,
                too_many_lines=too_many_lines, cold_too_many_lines=cold_too_many_lines,
                stale=stale, pinned=pinned, security_findings=security,
                duplicate_pairs=[f"{a} ~ {b} ({score:.2f})" for score, a, b in duplicate_pairs[:10]],
                errors=errors, warnings=warnings)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workspace", type=Path)
    parser.add_argument("--memory-dir", type=Path)
    parser.add_argument("--index", type=Path, help="hot index (default: <memory-dir>/MEMORY.md)")
    parser.add_argument("--cold-index", type=Path, help="cold index (default: <memory-dir>/MEMORY-INDEX.md)")
    parser.add_argument("--max-index-lines", type=int, default=200, help="advisory per index; zero disables")
    parser.add_argument("--max-line-chars", type=int, default=200, help="advisory; zero disables")
    parser.add_argument("--stale-days", type=int, default=180, help="advisory; zero disables")
    parser.add_argument("--hot-limit", type=int, default=3000, help="hot index char budget; zero disables")
    parser.add_argument("--dup-threshold", type=float, default=0.9, help="near-duplicate Jaccard; zero disables")
    parser.add_argument("--fail-on-security", action="store_true", help="exit 1 when the security scan finds anything")
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--strict", action="store_true")
    parser.add_argument("--verbose", action="store_true")
    args = parser.parse_args()
    memory_dir = (args.memory_dir or default_memory_dir(workspace_root(args.workspace))).resolve()
    index = args.index.resolve() if args.index else memory_dir / "MEMORY.md"
    cold_index = args.cold_index.resolve() if args.cold_index else None
    result = lint(memory_dir, index, cold_index, max_index_lines=args.max_index_lines,
                  max_line_chars=args.max_line_chars, stale_days=args.stale_days,
                  hot_limit=args.hot_limit, dup_threshold=args.dup_threshold)
    errors, warnings = result["errors"], result["warnings"]
    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    elif errors or warnings or args.verbose:
        print(f"记忆巡检：热 {result['index_lines']} 行 / {result['hot_chars']} 字；"
              f"冷 {result['cold_index_lines']} 行；{result['files']} 个文件，"
              f"{len(errors)} 项错误，{len(warnings)} 项建议")
        if args.verbose:
            for level, items in (("错误", errors), ("建议", warnings)):
                for item in items:
                    print(f"- {level}：{item}")
    return int((args.strict and bool(errors)) or (args.fail_on_security and bool(result["security_findings"])))


if __name__ == "__main__":
    sys.exit(main())
