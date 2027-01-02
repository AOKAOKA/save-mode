#!/usr/bin/env python3
"""Search the session index built by session-index.py.

Short words and 2-character Chinese run as a LIKE fallback; everything else
uses the trigram FTS index. Hits carry a snippet plus neighbouring rows so the
caller can see the decision in context.
"""

from __future__ import annotations

import argparse
import gzip
import json
import re
import sqlite3
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
import sys as _sm_sys, os as _sm_os
_sm_dir = _sm_os.path.dirname(_sm_os.path.abspath(__file__))
if _sm_dir not in _sm_sys.path:
    _sm_sys.path.insert(0, _sm_dir)
from save_mode_stdio import ensure_utf8_stdio
ensure_utf8_stdio()

HERE = Path(__file__).resolve().parent
sys.dont_write_bytecode = True
sys.path.insert(0, str(HERE))
from save_mode_state import workspace_root

CJK = re.compile(r"[㐀-鿿]")
BEIJING = timezone(timedelta(hours=8))


def default_db(workspace):
    return workspace / "assistant" / ".hooks" / "sessions.db"


def default_archive_dir(workspace):
    return workspace / "assistant" / ".hooks" / "session-archive"


MAX_ARCHIVE_BYTES = 64 * 1024 * 1024
MAX_ARCHIVE_ROWS = 200_000


def search_archives(archive_dir, words, *, any_terms, limit, session, role, after, before):
    """Scan exported gzip JSONL archives on demand (bounded, read-only)."""
    if limit <= 0 or not archive_dir.is_dir():
        return []
    folded = [word.casefold() for word in words]
    hits = []
    for path in sorted(archive_dir.glob("*.jsonl.gz")):
        if path.is_symlink() or not path.is_file():
            continue
        try:
            if path.stat().st_size > MAX_ARCHIVE_BYTES:
                continue
            rows_seen = 0
            with gzip.open(path, "rt", encoding="utf-8", errors="replace") as stream:
                for line_no, line in enumerate(stream, 1):
                    rows_seen += 1
                    if rows_seen > MAX_ARCHIVE_ROWS:
                        break
                    try:
                        row = json.loads(line)
                    except ValueError:
                        continue
                    if not isinstance(row, dict):
                        continue
                    if session and row.get("session_id") != session:
                        continue
                    if role and row.get("role") != role:
                        continue
                    ts = row.get("ts")
                    ts = float(ts) if isinstance(ts, (int, float)) else 0.0
                    if after is not None and ts < after:
                        continue
                    if before is not None and ts > before:
                        continue
                    content = str(row.get("content") or "")
                    haystack = content.casefold()
                    matched = (any(word in haystack for word in folded) if any_terms
                               else all(word in haystack for word in folded))
                    if not matched:
                        continue
                    hits.append({
                        "session_id": str(row.get("session_id") or ""),
                        "file": str(path),
                        "source_file": row.get("file"),
                        "seq": int(row.get("seq") or line_no),
                        "role": str(row.get("role") or "?"),
                        "tool_name": row.get("tool_name"),
                        "time": (datetime.fromtimestamp(ts, BEIJING).strftime("%Y-%m-%d %H:%M:%S")
                                 if ts else "—"),
                        "snippet": make_snippet(content, words),
                        "context": [],
                    })
                    if len(hits) >= limit:
                        return hits
        except (OSError, EOFError):
            continue
    return hits


def archive_stats(archive_dir):
    """Count exported archives and sum sizes/rows (rows from manifest when present)."""
    if not archive_dir.is_dir():
        return {"archives": 0, "archive_size_mb": 0.0, "archive_size_bytes": 0, "archive_rows": 0}
    files = [p for p in archive_dir.glob("*.jsonl.gz") if p.is_file() and not p.is_symlink()]
    size = sum(p.stat().st_size for p in files)
    rows = 0
    manifest = archive_dir / "manifest.json"
    if manifest.is_file() and not manifest.is_symlink():
        try:
            data = json.loads(manifest.read_text(encoding="utf-8"))
            names = {p.name for p in files}
            if isinstance(data, list):
                rows = sum(int(item.get("rows") or 0) for item in data
                           if isinstance(item, dict) and item.get("file") in names)
        except (OSError, ValueError, TypeError):
            rows = 0
    return {"archives": len(files), "archive_size_mb": round(size / 1024 / 1024, 1),
            "archive_size_bytes": size, "archive_rows": rows}


def parse_when(value, *, end=False):
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        parsed = datetime.strptime(value, "%Y-%m-%d")
        if end:
            parsed = parsed.replace(hour=23, minute=59, second=59)
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=BEIJING)
    return parsed.timestamp()


def needs_like(words):
    # Trigram FTS splits tokens on punctuation (hyphen, dot, colon...), so a word
    # with punctuation such as `deepseek-v4.1` must use substring LIKE to avoid
    # false misses. Only plain alphanumeric/CJK words >= 3 chars are safe for FTS.
    for word in words:
        if len(word) < 3:
            return True
        cjk = len(CJK.findall(word))
        if 0 < cjk < 3:
            return True
        if not all(ch.isalnum() for ch in word):
            return True
    return False


def escape_like(word):
    return word.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def make_snippet(text, words, width=260):
    folded = text.casefold()
    positions = [pos for pos in (folded.find(word.casefold()) for word in words) if pos >= 0]
    pos = min(positions) if positions else 0
    start = max(0, pos - 80)
    end = min(len(text), start + width)
    part = text[start:end]
    for word in words:
        index = part.casefold().find(word.casefold())
        if index >= 0:
            part = part[:index] + ">>>" + part[index:index + len(word)] + "<<<" + part[index + len(word):]
            break
    return ("…" if start else "") + " ".join(part.split()) + ("…" if end < len(text) else "")


def hit_rows(conn, words, *, use_like, limit, session, role, after, before, prefer_text, any_terms):
    filters, extra = [], []
    if session:
        filters.append("m.session_id = ?")
        extra.append(session)
    if role:
        filters.append("m.role = ?")
        extra.append(role)
    if after is not None:
        filters.append("m.ts >= ?")
        extra.append(after)
    if before is not None:
        filters.append("m.ts <= ?")
        extra.append(before)
    columns = "m.id, m.session_id, m.file, m.seq, m.role, m.ts, m.tool_name, m.content"
    if use_like:
        likes = ["m.content LIKE ? ESCAPE '\\'" for _ in words]
        where = [("(" + " OR ".join(likes) + ")") if any_terms else " AND ".join(likes)] + filters
        order = "(m.role = 'tool') ASC, m.ts DESC" if prefer_text else "m.ts DESC"
        sql = f"SELECT {columns} FROM messages m WHERE {' AND '.join(where)} ORDER BY {order} LIMIT ?"
        params = [f"%{escape_like(word)}%" for word in words] + extra + [limit]
    else:
        joiner = " OR " if any_terms else " AND "
        match = joiner.join('"' + word.replace('"', '""') + '"' for word in words)
        order = "(m.role = 'tool') ASC, rank" if prefer_text else "rank"
        sql = (f"SELECT {columns} FROM messages_fts JOIN messages m ON m.id=messages_fts.rowid "
               f"WHERE messages_fts MATCH ?" + (f" AND {' AND '.join(filters)}" if filters else "") +
               f" ORDER BY {order} LIMIT ?")
        params = [match] + extra + [limit]
    return conn.execute(sql, params).fetchall()


def context_rows(conn, file, seq, span):
    if span <= 0:
        return []
    rows = conn.execute(
        "SELECT seq, role, tool_name, content FROM messages "
        "WHERE file=? AND seq BETWEEN ? AND ? AND seq != ? ORDER BY seq",
        (file, seq - span, seq + span, seq),
    ).fetchall()
    return [{"seq": row[0], "role": row[1], "tool_name": row[2], "text": row[3][:200]} for row in rows]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workspace", type=Path)
    parser.add_argument("--db", type=Path, help="index database (default: assistant/.hooks/sessions.db)")
    parser.add_argument("--limit", type=int, default=10)
    parser.add_argument("--session", help="exact session id")
    parser.add_argument("--role", choices=("user", "assistant", "tool"))
    parser.add_argument("--after", help="YYYY-MM-DD or ISO time (Beijing when naive)")
    parser.add_argument("--before", help="YYYY-MM-DD or ISO time (Beijing when naive)")
    parser.add_argument("--context", type=int, default=1, help="neighbour rows on each side; 0 disables")
    parser.add_argument("--prefer-text", action="store_true", help="put user/assistant rows before tool output")
    parser.add_argument("--any", action="store_true", help="match any keyword instead of all")
    parser.add_argument("--sessions", action="store_true", help="list indexed sessions instead of searching")
    parser.add_argument("--stats", action="store_true", help="show index health instead of searching")
    parser.add_argument("--include-archives", action="store_true",
                        help="also scan pruned-row gzip archives (default: assistant/.hooks/session-archive)")
    parser.add_argument("--archive-dir", type=Path, help="archive directory (implies --include-archives)")
    parser.add_argument("--only-archives", action="store_true",
                        help="search only exported gzip archives, without querying sessions.db")
    parser.add_argument("--json", action="store_true")
    parser.add_argument("terms", nargs="*")
    args = parser.parse_args()
    if not 1 <= args.limit <= 50:
        parser.error("--limit must be between 1 and 50")
    if not 0 <= args.context <= 5:
        parser.error("--context must be between 0 and 5")
    if args.sessions and args.stats:
        parser.error("--sessions 和 --stats 只能选一个")
    if args.sessions and (args.include_archives or args.archive_dir or args.only_archives):
        parser.error("--sessions 不支持归档选项")
    if args.stats and args.only_archives:
        parser.error("--only-archives 只用于关键词搜索")
    if args.stats and (args.terms or args.session or args.role or args.after or args.before or args.prefer_text or args.any):
        parser.error("--stats 不接受关键词或搜索过滤")
    if args.sessions and args.terms:
        parser.error("--sessions 不接受关键词")
    if args.sessions and (args.role or args.after or args.before):
        parser.error("--sessions 只支持 --session / --json")
    if not (args.sessions or args.stats) and not args.terms:
        parser.error("enter at least one keyword, --sessions, or --stats")
    words = " ".join(args.terms).split()

    workspace = workspace_root(args.workspace)
    db = (args.db or default_db(workspace)).resolve()
    only_archives = args.only_archives
    if not db.is_file() and not only_archives:
        print(f"会话索引不存在：{db}\n先运行：python3 -I hooks/session-index.py --workspace {workspace}",
              file=sys.stderr)
        return 1
    after = parse_when(args.after) if args.after else None
    before = parse_when(args.before, end=True) if args.before else None
    conn = sqlite3.connect(db) if db.is_file() else None
    use_like = False
    try:
        if conn is not None:
            conn.execute("PRAGMA query_only=ON")
        if args.stats:
            row = conn.execute(
                "SELECT COUNT(*), COALESCE(SUM(LENGTH(content)), 0), MIN(ts), MAX(ts) FROM messages"
            ).fetchone()
            sessions = conn.execute("SELECT COUNT(DISTINCT session_id) FROM messages").fetchone()[0]
            files, indexed_at = conn.execute("SELECT COUNT(*), MAX(indexed_at) FROM files").fetchone()
            archive_dir = (args.archive_dir or default_archive_dir(workspace)).resolve()
            info = {
                "path": str(db),
                "size_mb": round(db.stat().st_size / 1024 / 1024, 1),
                "sessions": sessions,
                "messages": row[0],
                "chars": row[1],
                "first": datetime.fromtimestamp(row[2], BEIJING).strftime("%Y-%m-%d %H:%M:%S") if row[2] else None,
                "last": datetime.fromtimestamp(row[3], BEIJING).strftime("%Y-%m-%d %H:%M:%S") if row[3] else None,
                "files": files,
                "last_indexed": datetime.fromtimestamp(indexed_at, BEIJING).strftime("%Y-%m-%d %H:%M:%S") if indexed_at else None,
                **archive_stats(archive_dir),
            }
            if args.json:
                print(json.dumps(info, ensure_ascii=False, indent=2))
            else:
                print(f"索引：{info['path']}（{info['size_mb']} MB）")
                print(f"会话：{sessions}   消息：{info['messages']}   字符：{info['chars'] / 1e6:.1f}M")
                print(f"首条：{info['first'] or '—'}   末条：{info['last'] or '—'}")
                print(f"文件：{files}   最后索引：{info['last_indexed'] or '—'}")
                print(f"归档：{info['archives']} 个文件 / {info['archive_size_mb']} MB / {info['archive_rows']} 条")
            return 0
        if args.sessions:
            sql = ("SELECT session_id, COUNT(*), MIN(ts), MAX(ts), MIN(file) FROM messages"
                   + (" WHERE session_id = ?" if args.session else "")
                   + " GROUP BY session_id ORDER BY MAX(ts) DESC")
            sessions = [
                {
                    "session_id": row[0],
                    "messages": row[1],
                    "first": datetime.fromtimestamp(row[2], BEIJING).strftime("%Y-%m-%d %H:%M:%S"),
                    "last": datetime.fromtimestamp(row[3], BEIJING).strftime("%Y-%m-%d %H:%M:%S"),
                    "file": row[4],
                }
                for row in conn.execute(sql, (args.session,) if args.session else ())
            ]
            if args.json:
                print(json.dumps(sessions, ensure_ascii=False, indent=2))
            else:
                if not sessions:
                    print("没有已索引的会话。")
                for item in sessions:
                    print(f"{item['session_id']}  {item['messages']:>7}  {item['first']}  {item['last']}")
                    print(f"    {item['file']}")
            return 0
        hits = []
        if not only_archives:
            use_like = needs_like(words)
            try:
                rows = hit_rows(conn, words, use_like=use_like, limit=args.limit, session=args.session,
                                role=args.role, after=after, before=before, prefer_text=args.prefer_text,
                                any_terms=args.any)
            except sqlite3.OperationalError:
                if use_like:
                    raise
                use_like = True
                rows = hit_rows(conn, words, use_like=True, limit=args.limit, session=args.session,
                                role=args.role, after=after, before=before, prefer_text=args.prefer_text,
                                any_terms=args.any)
            for row in rows:
                _, session_id, file, seq, role, ts, tool_name, content = row
                hits.append({
                    "session_id": session_id,
                    "file": file,
                    "seq": seq,
                    "role": role,
                    "tool_name": tool_name,
                    "time": datetime.fromtimestamp(ts, BEIJING).strftime("%Y-%m-%d %H:%M:%S"),
                    "snippet": make_snippet(content, words),
                    "context": context_rows(conn, file, seq, args.context),
                })
    finally:
        if conn is not None:
            conn.close()
    if args.include_archives or args.archive_dir or only_archives:
        archive_dir = (args.archive_dir or default_archive_dir(workspace)).resolve()
        remaining = max(0, args.limit - len(hits))
        hits.extend(search_archives(archive_dir, words, any_terms=args.any, limit=remaining,
                                    session=args.session, role=args.role,
                                    after=after, before=before))

    if args.json:
        print(json.dumps(hits, ensure_ascii=False, indent=2))
        return 0
    if not hits:
        print("没有命中。")
        return 0
    for index, hit in enumerate(hits, 1):
        label = f"  {hit['tool_name']}" if hit["tool_name"] else ""
        print(f"[{index}] {hit['time']}  {hit['role']}{label}  session={hit['session_id']}")
        print(f"    {hit['file']}  (seq {hit['seq']})")
        print(f"    {hit['snippet']}")
        for item in hit["context"]:
            tool = f" {item['tool_name']}" if item["tool_name"] else ""
            print(f"    ↳ {item['role']}{tool}: {' '.join(item['text'].split())[:160]}")
        print()
    mode = "归档" if only_archives else ("LIKE" if use_like else "FTS")
    print(f"{len(hits)} 条命中（{mode}）")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except sqlite3.DatabaseError as exc:
        print(f"会话索引读取失败：{exc}；可运行 session-index.py --rebuild 重建", file=sys.stderr)
        sys.exit(1)
