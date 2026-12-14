#!/usr/bin/env python3
"""Search the session index built by session-index.py.

Short words and 2-character Chinese run as a LIKE fallback; everything else
uses the trigram FTS index. Hits carry a snippet plus neighbouring rows so the
caller can see the decision in context.
"""

from __future__ import annotations

import argparse
import json
import re
import sqlite3
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.dont_write_bytecode = True
sys.path.insert(0, str(HERE))
from save_mode_state import workspace_root

CJK = re.compile(r"[㐀-鿿]")
BEIJING = timezone(timedelta(hours=8))


def default_db(workspace):
    return workspace / "assistant" / ".hooks" / "sessions.db"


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
    return any(len(word) < 3 for word in words) or any(
        0 < len(CJK.findall(word)) < 3 for word in words
    )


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


def hit_rows(conn, words, *, use_like, limit, session, role, after, before, prefer_text):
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
        where = ["m.content LIKE ? ESCAPE '\\'" for _ in words] + filters
        order = "(m.role = 'tool') ASC, m.ts DESC" if prefer_text else "m.ts DESC"
        sql = f"SELECT {columns} FROM messages m WHERE {' AND '.join(where)} ORDER BY {order} LIMIT ?"
        params = [f"%{escape_like(word)}%" for word in words] + extra + [limit]
    else:
        match = " AND ".join('"' + word.replace('"', '""') + '"' for word in words)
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
    parser.add_argument("--sessions", action="store_true", help="list indexed sessions instead of searching")
    parser.add_argument("--json", action="store_true")
    parser.add_argument("terms", nargs="*")
    args = parser.parse_args()
    if not 1 <= args.limit <= 50:
        parser.error("--limit must be between 1 and 50")
    if not 0 <= args.context <= 5:
        parser.error("--context must be between 0 and 5")
    if args.sessions and args.terms:
        parser.error("--sessions 不接受关键词")
    if args.sessions and (args.role or args.after or args.before):
        parser.error("--sessions 只支持 --session / --json")
    if not args.sessions and not args.terms:
        parser.error("enter at least one keyword or use --sessions")
    words = " ".join(args.terms).split()

    workspace = workspace_root(args.workspace)
    db = (args.db or default_db(workspace)).resolve()
    if not db.is_file():
        print(f"会话索引不存在：{db}\n先运行：python3 -I hooks/session-index.py --workspace {workspace}",
              file=sys.stderr)
        return 1
    after = parse_when(args.after) if args.after else None
    before = parse_when(args.before, end=True) if args.before else None
    conn = sqlite3.connect(db)
    try:
        conn.execute("PRAGMA query_only=ON")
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
        use_like = needs_like(words)
        try:
            rows = hit_rows(conn, words, use_like=use_like, limit=args.limit, session=args.session,
                            role=args.role, after=after, before=before, prefer_text=args.prefer_text)
        except sqlite3.OperationalError:
            if use_like:
                raise
            use_like = True
            rows = hit_rows(conn, words, use_like=True, limit=args.limit, session=args.session,
                            role=args.role, after=after, before=before, prefer_text=args.prefer_text)
        if not rows and not use_like:
            use_like = True
            rows = hit_rows(conn, words, use_like=True, limit=args.limit, session=args.session,
                            role=args.role, after=after, before=before, prefer_text=args.prefer_text)
        hits = []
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
        conn.close()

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
    mode = "LIKE" if use_like else "FTS"
    print(f"{len(hits)} 条命中（{mode}）")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except sqlite3.DatabaseError as exc:
        print(f"会话索引读取失败：{exc}；可运行 session-index.py --rebuild 重建", file=sys.stderr)
        sys.exit(1)
