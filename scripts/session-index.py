#!/usr/bin/env python3
"""Incrementally index Claude JSONL transcripts into a private FTS5 database.

The index is read-only with respect to the transcripts: it only reads new bytes
and stores redacted text in ``assistant/.hooks/sessions.db`` (mode 0600).
Tool output is clipped to a head/tail window so a multi-megabyte result cannot
dominate the trigram index.
"""

from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import os
import re
import sqlite3
import sys
import time
from datetime import datetime, timezone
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
from save_mode_redact import redact
from save_mode_state import lock, private_dir, workspace_root
from save_mode_transcript import INTERNAL

DEFAULT_MAX_TOOL = 2048
DEFAULT_MAX_TEXT = 4096
SCHEMA = """
PRAGMA journal_mode=WAL;
PRAGMA synchronous=NORMAL;
CREATE TABLE IF NOT EXISTS messages(
    id INTEGER PRIMARY KEY,
    session_id TEXT NOT NULL,
    file TEXT NOT NULL,
    seq INTEGER NOT NULL,
    role TEXT NOT NULL,
    ts REAL NOT NULL,
    content TEXT NOT NULL,
    tool_name TEXT,
    uuid TEXT
);
CREATE UNIQUE INDEX IF NOT EXISTS messages_uuid ON messages(session_id, uuid);
CREATE INDEX IF NOT EXISTS messages_file_seq ON messages(file, seq);
CREATE INDEX IF NOT EXISTS messages_ts ON messages(ts);
CREATE VIRTUAL TABLE IF NOT EXISTS messages_fts USING fts5(
    content, content='messages', content_rowid='id', tokenize='trigram'
);
CREATE TRIGGER IF NOT EXISTS messages_ai AFTER INSERT ON messages BEGIN
    INSERT INTO messages_fts(rowid, content) VALUES (new.id, new.content);
END;
CREATE TRIGGER IF NOT EXISTS messages_ad AFTER DELETE ON messages BEGIN
    INSERT INTO messages_fts(messages_fts, rowid, content) VALUES('delete', old.id, old.content);
END;
CREATE TRIGGER IF NOT EXISTS messages_au AFTER UPDATE ON messages BEGIN
    INSERT INTO messages_fts(messages_fts, rowid, content) VALUES('delete', old.id, old.content);
    INSERT INTO messages_fts(rowid, content) VALUES (new.id, new.content);
END;
CREATE TABLE IF NOT EXISTS files(
    path TEXT PRIMARY KEY,
    size INTEGER NOT NULL,
    mtime REAL NOT NULL,
    offset INTEGER NOT NULL,
    rows INTEGER NOT NULL DEFAULT 0,
    indexed_at REAL NOT NULL DEFAULT 0
);
"""


def slug_for(workspace):
    return re.sub(r"[^a-zA-Z0-9-]", "-", str(workspace))


def default_transcript_dir(workspace):
    config = Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude").expanduser()
    return config / "projects" / slug_for(workspace)


def default_db(workspace):
    return workspace / "assistant" / ".hooks" / "sessions.db"


def default_archive_dir(workspace):
    return workspace / "assistant" / ".hooks" / "session-archive"


def parse_ts(value):
    if not isinstance(value, str):
        return 0.0
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00")).timestamp()
    except (OSError, OverflowError, ValueError):
        return 0.0


def clip(text, limit):
    if limit <= 0 or len(text) <= limit:
        return text
    head, tail = limit * 3 // 4, limit // 4
    return text[:head] + "\n…[truncated]…\n" + text[-tail:]


def block_text(value):
    if isinstance(value, str):
        return value
    if isinstance(value, list):
        return "\n".join(str(block.get("text", "")) for block in value if isinstance(block, dict))
    return ""


def extract(row, max_tool, max_text):
    if row.get("isMeta"):
        return None
    message = row.get("message")
    if not isinstance(message, dict):
        return None
    content = message.get("content")
    parts, tools = [], []
    is_tool = False
    if isinstance(content, str):
        text = INTERNAL.sub("", content).strip()
        if text:
            parts.append(text)
    elif isinstance(content, list):
        for block in content:
            if not isinstance(block, dict):
                continue
            kind = block.get("type")
            if kind == "text":
                text = INTERNAL.sub("", str(block.get("text", ""))).strip()
                if text:
                    parts.append(text)
            elif kind == "tool_use":
                name = str(block.get("name", "tool"))
                tools.append(name)
                payload = block.get("input", {})
                if name in {"Write", "Edit", "MultiEdit", "NotebookEdit"} and isinstance(payload, dict):
                    payload = {key: payload[key] for key in ("file_path", "path") if key in payload}
                parts.append(f"[tool:{name}]\n{json.dumps(payload, ensure_ascii=False)}")
            elif kind == "tool_result":
                is_tool = True
                text = block_text(block.get("content")).strip()
                if text:
                    parts.append(text)
    text = "\n".join(part for part in parts if part)
    if not text:
        return None
    role = "tool" if is_tool else str(message.get("role") or row.get("type") or "?")
    return role, clip(redact(text), max_tool if is_tool else max_text), ",".join(tools) or None


def setup(conn):
    conn.executescript(SCHEMA)
    # Older databases lack fingerprint columns; add them in place (first pass
    # re-scans existing files once because legacy rows have empty head_sig).
    cols = {row[1] for row in conn.execute("PRAGMA table_info(files)").fetchall()}
    for col, decl in (("inode", "INTEGER NOT NULL DEFAULT 0"),
                      ("head_sig", "TEXT NOT NULL DEFAULT ''"),
                      ("tail_sig", "TEXT NOT NULL DEFAULT ''")):
        if col not in cols:
            conn.execute(f"ALTER TABLE files ADD COLUMN {col} {decl}")
    conn.commit()


def _sigs(stream, offset):
    """Fingerprint the head and the last 256 bytes before `offset`."""
    head_n = min(512, offset)
    stream.seek(0)
    head = stream.read(head_n)
    tail_n = min(256, offset)
    stream.seek(offset - tail_n)
    tail = stream.read(tail_n)
    return hashlib.sha1(head).hexdigest(), hashlib.sha1(tail).hexdigest()


def _reset_file(conn, path):
    conn.execute("DELETE FROM messages WHERE file=?", (str(path),))
    conn.execute("DELETE FROM files WHERE path=?", (str(path),))


def index_file(conn, path, max_tool, max_text):
    path = Path(path)
    info = path.stat()
    record = conn.execute(
        "SELECT size, offset, inode, head_sig, tail_sig FROM files WHERE path=?", (str(path),)
    ).fetchone()
    offset = record[1] if record else 0
    indexed = duplicates = 0
    started = time.time()
    with path.open("rb") as stream:
        if record and (info.st_size < offset or not record[3]
                       or (record[2] and record[2] != info.st_ino)
                       or _sigs(stream, offset) != (record[3], record[4])):
            _reset_file(conn, path)
            record = None
            offset = 0
        seq = conn.execute(
            "SELECT COALESCE(MAX(seq), -1) + 1 FROM messages WHERE file=?", (str(path),)
        ).fetchone()[0]
        stream.seek(offset)
        while True:
            raw = stream.readline()
            if not raw or not raw.endswith(b"\n"):
                break
            offset = stream.tell()
            try:
                row = json.loads(raw)
            except Exception:
                continue
            if not isinstance(row, dict) or row.get("type") not in {"user", "assistant"}:
                continue
            got = extract(row, max_tool, max_text)
            if not got:
                continue
            role, content, tool_name = got
            session_id = str(row.get("sessionId") or path.stem)
            uuid = row.get("uuid") if isinstance(row.get("uuid"), str) else None
            cursor = conn.execute(
                "INSERT OR IGNORE INTO messages(session_id,file,seq,role,ts,content,tool_name,uuid) "
                "VALUES (?,?,?,?,?,?,?,?)",
                (session_id, str(path), seq, role, parse_ts(row.get("timestamp")), content, tool_name, uuid),
            )
            if cursor.rowcount:
                seq += 1
                indexed += 1
            else:
                duplicates += 1
        head_sig, tail_sig = _sigs(stream, offset)
    total_rows = conn.execute("SELECT COUNT(*) FROM messages WHERE file=?", (str(path),)).fetchone()[0]
    conn.execute(
        "INSERT INTO files(path,size,mtime,offset,rows,indexed_at,inode,head_sig,tail_sig) "
        "VALUES (?,?,?,?,?,?,?,?,?) "
        "ON CONFLICT(path) DO UPDATE SET size=excluded.size, mtime=excluded.mtime, "
        "offset=excluded.offset, rows=excluded.rows, indexed_at=excluded.indexed_at, "
        "inode=excluded.inode, head_sig=excluded.head_sig, tail_sig=excluded.tail_sig",
        (str(path), info.st_size, info.st_mtime, offset, total_rows, time.time(), info.st_ino, head_sig, tail_sig),
    )
    conn.commit()
    return indexed, duplicates, time.time() - started


def _chmod_db(db):
    for path in (db, Path(str(db) + "-wal"), Path(str(db) + "-shm")):
        if path.exists():
            try:
                os.chmod(path, 0o600)
            except OSError:
                pass


def reclaim_space(conn):
    """Rebuild the external-content FTS5 table and compact the database file.

    Deleting rows only writes FTS delete markers into old segments; VACUUM alone
    leaves those segments in place. A full FTS5 rebuild drops them first.
    """
    conn.execute("INSERT INTO messages_fts(messages_fts) VALUES('rebuild')")
    conn.commit()
    conn.execute("VACUUM")
    conn.commit()


def snapshot_before_prune(conn, db):
    """Keep a compact copy of the database right before a destructive prune."""
    target = db.with_name(db.name + ".pre-prune.bak")
    if target.exists():
        target.unlink()
    conn.execute("VACUUM INTO ?", (str(target),))
    try:
        os.chmod(target, 0o600)
    except OSError:
        pass
    return target


def _archive_path(archive_dir, stamp, label):
    slug = re.sub(r"[^A-Za-z0-9_.-]+", "-", label).strip("-")[:60] or "archive"
    target = archive_dir / f"{stamp}-{slug}.jsonl.gz"
    index = 1
    while target.exists():
        target = archive_dir / f"{stamp}-{slug}-{index}.jsonl.gz"
        index += 1
    return target


def update_manifest(archive_dir, entry):
    """Append one archive entry to manifest.json (atomic, private)."""
    manifest = archive_dir / "manifest.json"
    entries = []
    if manifest.is_file() and not manifest.is_symlink():
        try:
            data = json.loads(manifest.read_text(encoding="utf-8"))
            if isinstance(data, list):
                entries = data
        except (OSError, ValueError):
            entries = []
    entries.append(entry)
    tmp = manifest.with_name(manifest.name + ".tmp")
    tmp.write_text(json.dumps(entries, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.chmod(tmp, 0o600)
    os.replace(tmp, manifest)


def write_archive(archive_dir, stamp, label, rows, sources=None):
    """Write redacted rows to a private gzip JSONL archive; returns (path, count)."""
    private_dir(archive_dir)
    target = _archive_path(archive_dir, stamp, label)
    tmp = target.with_name(target.name + ".tmp")
    count = 0
    try:
        with gzip.open(tmp, "wt", encoding="utf-8") as stream:
            for row in rows:
                stream.write(json.dumps(row, ensure_ascii=False) + "\n")
                count += 1
        os.chmod(tmp, 0o600)
        os.replace(tmp, target)
    except BaseException:
        try:
            tmp.unlink()
        except OSError:
            pass
        raise
    digest = hashlib.sha256(target.read_bytes()).hexdigest()
    update_manifest(archive_dir, {
        "created_at": datetime.now(timezone.utc).isoformat(),
        "file": target.name,
        "label": label,
        "rows": count,
        "sha256": digest,
        "sources": list(sources or []),
    })
    return target, count


def archive_row(row, file):
    session_id, seq, role, ts, content, tool_name, uuid = row
    return {
        "file": file,
        "session_id": session_id,
        "seq": seq,
        "role": role,
        "ts": ts,
        "time": datetime.fromtimestamp(ts, timezone.utc).isoformat() if ts else None,
        "tool_name": tool_name,
        "uuid": uuid,
        "content": content,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workspace", type=Path)
    parser.add_argument("--db", type=Path, help="index database (default: assistant/.hooks/sessions.db)")
    parser.add_argument("--transcript-dir", type=Path, help="Claude project transcript directory")
    parser.add_argument("--max-tool-chars", type=int, default=DEFAULT_MAX_TOOL)
    parser.add_argument("--max-text-chars", type=int, default=DEFAULT_MAX_TEXT)
    parser.add_argument("--rebuild", action="store_true", help="delete and rebuild the whole index")
    parser.add_argument("--prune-missing", action="store_true",
                        help="delete rows for transcripts that no longer exist")
    parser.add_argument("--prune-older-than", type=int, default=0, metavar="DAYS",
                        help="delete indexed messages older than DAYS days and VACUUM (0 = disabled)")
    parser.add_argument("--archive-dir", type=Path,
                        help="pruned-row archive directory (default: assistant/.hooks/session-archive)")
    parser.add_argument("--archive-missing", "--archive-pruned", dest="archive_missing", action="store_true",
                        help="export rows to gzip JSONL archives before --prune-missing/--prune-older-than deletes them")
    parser.add_argument("--no-pre-prune-snapshot", dest="pre_prune_snapshot", action="store_false",
                        default=True, help="skip the automatic VACUUM INTO snapshot before pruning")
    parser.add_argument("--verbose", action="store_true")
    args = parser.parse_args()
    if args.archive_missing and not (args.prune_missing or args.prune_older_than > 0):
        parser.error("--archive-missing 需要配合 --prune-missing 或 --prune-older-than")

    workspace = workspace_root(args.workspace)
    db = (args.db or default_db(workspace)).resolve()
    archive_dir = (args.archive_dir or default_archive_dir(workspace)).resolve()
    transcripts = (args.transcript_dir or default_transcript_dir(workspace)).resolve()
    if not transcripts.is_dir():
        print(f"会话索引：无会话目录 {transcripts}")
        return 0
    files = sorted(transcripts.glob("*.jsonl"))
    if not files and not args.prune_missing:
        print(f"会话索引：无会话记录 {transcripts}")
        return 0

    private_dir(db.parent)
    size_before = db.stat().st_size if db.is_file() else 0
    try:
        with lock(db.parent / ".session-index.lock", timeout=120):
            if args.rebuild:
                for path in (db, Path(str(db) + "-wal"), Path(str(db) + "-shm")):
                    if path.exists():
                        path.unlink()
            conn = sqlite3.connect(db)
            try:
                setup(conn)
                total_indexed = total_dups = 0
                for path in files:
                    indexed, duplicates, seconds = index_file(
                        conn, path, args.max_tool_chars, args.max_text_chars
                    )
                    total_indexed += indexed
                    total_dups += duplicates
                    if args.verbose or indexed or duplicates:
                        print(f"  {path.name}: +{indexed} rows, {duplicates} dup, {seconds:.1f}s")
                current = {str(path) for path in files}
                known = {row[0] for row in conn.execute("SELECT path FROM files").fetchall()}
                missing = sorted(known - current)
                pruned = 0
                pruned_old = 0
                archived_rows = archived_files = 0
                snapshot = None
                stamp = time.strftime("%Y%m%d-%H%M%S")
                cutoff = time.time() - args.prune_older_than * 86400 if args.prune_older_than > 0 else 0
                will_prune_missing = bool(missing and args.prune_missing and any(
                    conn.execute("SELECT 1 FROM messages WHERE file=? LIMIT 1", (path,)).fetchone()
                    for path in missing))
                will_prune_old = bool(args.prune_older_than > 0 and conn.execute(
                    "SELECT 1 FROM messages WHERE ts > 0 AND ts < ? LIMIT 1", (cutoff,)).fetchone())
                if args.pre_prune_snapshot and (will_prune_missing or will_prune_old):
                    snapshot = snapshot_before_prune(conn, db)
                if missing and args.prune_missing:
                    for path in missing:
                        if args.archive_missing:
                            rows = conn.execute(
                                "SELECT session_id, seq, role, ts, content, tool_name, uuid "
                                "FROM messages WHERE file=? ORDER BY seq", (path,)).fetchall()
                            if rows:
                                target, count = write_archive(
                                    archive_dir, stamp, Path(path).stem,
                                    (archive_row(row, path) for row in rows),
                                    sources=[path])
                                archived_files += 1
                                archived_rows += count
                                if args.verbose:
                                    print(f"  归档 {Path(path).name}: {count} 条 → {target}")
                        conn.execute("DELETE FROM messages WHERE file=?", (path,))
                        conn.execute("DELETE FROM files WHERE path=?", (path,))
                        pruned += 1
                    conn.commit()
                if args.prune_older_than > 0:
                    if args.archive_missing and will_prune_old:
                        old_rows = conn.execute(
                            "SELECT session_id, seq, role, ts, content, tool_name, uuid, file "
                            "FROM messages WHERE ts > 0 AND ts < ? ORDER BY ts", (cutoff,)).fetchall()
                        target, count = write_archive(
                            archive_dir, stamp, f"older-than-{args.prune_older_than}d",
                            (archive_row(row[:7], row[7]) for row in old_rows),
                            sources=sorted({row[7] for row in old_rows}))
                        archived_files += 1
                        archived_rows += count
                        if args.verbose:
                            print(f"  归档过旧消息: {count} 条 → {target}")
                    cursor = conn.execute(
                        "DELETE FROM messages WHERE ts > 0 AND ts < ?", (cutoff,))
                    pruned_old = max(0, cursor.rowcount)
                    conn.commit()
                reclaimed = ""
                if pruned or pruned_old:
                    reclaim_space(conn)
                    size_after = db.stat().st_size
                    reclaimed = (f"，已重建 FTS 并 VACUUM"
                                 f"（{size_before / 1024 / 1024:.1f} → {size_after / 1024 / 1024:.1f} MB）")
                conn.execute("PRAGMA optimize")
                conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
                rows = conn.execute("SELECT COUNT(*) FROM messages").fetchone()[0]
                chars = conn.execute("SELECT COALESCE(SUM(LENGTH(content)), 0) FROM messages").fetchone()[0]
                _chmod_db(db)
                snapshot_dir = db.parent / "session-snapshots"
                snapshotted = sum(
                    1 for path in missing
                    if (snapshot_dir / (Path(path).stem + ".jsonl.gz")).is_file())
                missing_detail = ""
                if missing and not pruned:
                    unsnapshotted = len(missing) - snapshotted
                    missing_detail = (
                        f"，缺失 {len(missing)} 个旧文件"
                        f"（{snapshotted} 个有快照兜底，{unsnapshotted} 个无快照；"
                        "索引仍可搜索，--prune-missing 会删索引记录）")
                print(f"会话索引：{len(files)} 个文件，{rows} 条消息，"
                      f"{chars / 1e6:.1f}M 字符，{db.stat().st_size / 1024 / 1024:.1f} MB"
                      + (f"，本次 +{total_indexed} 条" if total_indexed else "，无新增")
                      + (f"，重复 {total_dups}" if total_dups else "")
                      + (f"，清理 {pruned} 个缺失文件" if pruned else "")
                      + (f"，清理 {pruned_old} 条过旧消息" if pruned_old else "")
                      + reclaimed
                      + (f"，已归档 {archived_rows} 条到 {archive_dir}" if archived_rows else "")
                      + (f"，清理前快照 {snapshot.name}" if snapshot else "")
                      + missing_detail)
            finally:
                conn.close()
    except sqlite3.DatabaseError as exc:
        print(f"会话索引失败：{exc}；可加 --rebuild 重建 {db}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
