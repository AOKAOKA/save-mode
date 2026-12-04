#!/usr/bin/env python3
"""Optional SessionEnd hook: retain a short, redacted preview of a completed turn."""

import argparse
import json
import re
import sys
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.dont_write_bytecode = True
sys.path.insert(0, str(HERE))
from save_mode_state import lock, read_rows, workspace_root, write_rows
from save_mode_transcript import blocks, current_turn, text_of

INBOX_NAME = "session-inbox.jsonl"
REDACTIONS = (
    (re.compile(r"-----BEGIN [^\n-]*PRIVATE KEY-----.*?(?:-----END [^\n-]*PRIVATE KEY-----|\Z)", re.DOTALL),
     "[REDACTED]"),
    (re.compile(r"(?i)\b((?:bearer|basic)\s+)[A-Za-z0-9._~+/=-]+"), r"\1[REDACTED]"),
    (re.compile(r"(?i)((?:\b(?:api[_-]?key|[\w-]*token|secret|password|passwd|authorization|x-api-key)\b"
                r"|密钥|口令|密码|令牌)[\"']?\s*[:=：]\s*)"
                r"(?:\"(?:\\.|[^\"\\])*\"|'(?:\\.|[^'\\])*'|[^\s,;]+)"), r"\1[REDACTED]"),
    (re.compile(r"\b(?:sk-|gh[pousr]_|github_pat_|wbk[-_]|as_sk[-_]|AKIA)[A-Za-z0-9_-]{8,}\b"), "[REDACTED]"),
    (re.compile(r"(https?://)[^\s/@:]+:[^\s/@]+@"), r"\1[REDACTED]@"),
)


def preview(text, limit):
    for pattern, replacement in REDACTIONS:
        text = pattern.sub(replacement, text)
    return text if len(text) <= limit else text[:limit - 1] + "…"


def last_pair(path):
    user, following = current_turn(path)
    if user is None:
        return None
    question = text_of(user["message"].get("content"))
    reply, message_id, answered_at = [], None, None
    for row in following:
        if row["type"] != "assistant":
            continue
        if row.get("isApiErrorMessage") or any(block.get("type") == "tool_use" for block in blocks(row)):
            reply, message_id, answered_at = [], None, None
            continue
        message = row["message"]
        text = text_of(message.get("content"))
        if text:
            if not message_id or message.get("id") != message_id:
                reply = []
            message_id, answered_at = message.get("id"), row.get("timestamp")
            reply.append(text)
    return (question, "\n".join(reply), answered_at) if question and reply and answered_at else None


def time_of(row):
    try:
        return datetime.fromisoformat(row["ts"].replace("Z", "+00:00")).timestamp()
    except (AttributeError, KeyError, OSError, OverflowError, TypeError, ValueError):
        return 0


def update_inbox(inbox, record, *, retention_days, max_records, preview_chars):
    if record is None and not inbox.is_file():
        return
    with lock(inbox.parent / ".inbox.lock"):
        # A delayed hook must not expire a newer preview written while it waited.
        now = datetime.now().timestamp()
        cutoff = now - retention_days * 86400
        previous = read_rows(inbox)
        latest = {}
        # Existing rows are migrated to short previews as well, without touching a legacy archive.
        for row in sorted(previous + ([record] if record else []), key=time_of):
            sid = row.get("session_id")
            if not isinstance(sid, str) or not sid or not cutoff <= time_of(row) <= now:
                continue
            question, answer = (text_of(row.get(key)) for key in ("last_user", "last_assistant"))
            old = latest.get(sid)
            if question and answer and (old is None or time_of(old) < time_of(row)):
                latest[sid] = {"ts": row["ts"], "session_id": sid, "last_user": preview(question, preview_chars),
                               "last_assistant": preview(answer, preview_chars)}
        kept = sorted(latest.values(), key=time_of)[-max_records:]
        if kept != previous or (inbox.exists() and inbox.stat().st_mode & 0o777 != 0o600):
            write_rows(inbox, kept)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workspace", type=Path)
    parser.add_argument("--data-dir", type=Path)
    parser.add_argument("--retention-days", type=int, default=7)
    parser.add_argument("--max-records", type=int, default=100)
    parser.add_argument("--preview-chars", type=int, default=600)
    parser.add_argument("--disabled", action="store_true", help="do not read or capture a transcript; still prune old rows")
    parser.add_argument("--prune", action="store_true", help="apply retention now, without a hook event")
    parser.add_argument("--input", type=Path, help="read a hook event from a file instead of stdin")
    parser.add_argument("--transcript", type=Path, help="override the event's transcript_path")
    parser.add_argument("--verbose", action="store_true")
    args = parser.parse_args()
    for name, maximum in (("retention_days", 30), ("max_records", 200), ("preview_chars", 1200)):
        if not 1 <= getattr(args, name) <= maximum:
            parser.error(f"--{name.replace('_', '-')} must be between 1 and {maximum}")
    try:
        inbox = (args.data_dir or workspace_root(args.workspace) / "assistant" / ".hooks") / INBOX_NAME
        record = None
        if not args.disabled and not args.prune:
            event = json.loads(args.input.read_text(encoding="utf-8")) if args.input else json.load(sys.stdin)
            transcript, sid = args.transcript or event.get("transcript_path"), event.get("session_id")
            if transcript and isinstance(sid, str) and sid:
                try:
                    pair = last_pair(transcript)
                except OSError:
                    pair = None
                if pair:
                    record = {"ts": pair[2], "session_id": sid, "last_user": pair[0], "last_assistant": pair[1]}
        update_inbox(inbox, record, retention_days=args.retention_days,
                     max_records=args.max_records, preview_chars=args.preview_chars)
    except (AttributeError, OSError, RuntimeError, TypeError, ValueError) as exc:
        if args.verbose or args.prune:
            print(f"session-end-capture: {exc}", file=sys.stderr)
        return int(args.prune)  # A hook error must not block session exit.
    return 0


if __name__ == "__main__":
    sys.exit(main())
