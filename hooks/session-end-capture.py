#!/usr/bin/env python3
"""Capture a compact, read-only handoff record when a Claude session ends.

This script never calls a model and never edits the original transcript. It
only reads the tail of the transcript, takes the last user/assistant text
blocks, and appends one JSON line to assistant/.hooks/session-inbox.jsonl.

Designed to be safe as a SessionEnd command hook: any failure exits 0.
"""

from __future__ import annotations

import argparse
import contextlib
import datetime
import json
import os
import re
import subprocess
import sys
from pathlib import Path

WORKSPACE = Path(__file__).resolve().parents[2]
DEFAULT_DATA_DIR = WORKSPACE / "assistant" / ".hooks"
INBOX_NAME = "session-inbox.jsonl"

try:
    import fcntl
except ImportError:  # pragma: no cover - non-Unix fallback
    fcntl = None


def now_iso() -> str:
    return datetime.datetime.now().astimezone().isoformat(timespec="seconds")


def compact(text: str, limit: int = 300) -> str:
    text = re.sub(r"\s+", " ", str(text or "")).strip()
    return text[:limit]


def redact(text: str) -> str:
    """Remove common credential-shaped strings from captured previews."""
    text = re.sub(
        r"(?i)\b(api[_-]?key|token|secret|password|passwd|authorization)\b"
        r"\s*[:=]\s*[^\s,;]{4,}",
        r"\1=***",
        text,
    )
    text = re.sub(r"\b(sk|ghp|gho|wbk|as_sk)[-_][A-Za-z0-9_\-]{10,}", "***", text)
    text = re.sub(r"(?i)\bbearer\s+[A-Za-z0-9._\-]{12,}", "Bearer ***", text)
    return text


def read_input(path: str | None) -> dict:
    raw = Path(path).read_text(encoding="utf-8") if path else sys.stdin.read()
    if not raw.strip():
        return {}
    data = json.loads(raw)
    return data if isinstance(data, dict) else {}


def tail_bytes(path: Path, limit: int = 512 * 1024) -> str:
    with path.open("rb") as handle:
        handle.seek(0, os.SEEK_END)
        size = handle.tell()
        if size > limit:
            handle.seek(size - limit)
        else:
            handle.seek(0)
        data = handle.read()
    return data.decode("utf-8", errors="ignore")


def message_text(message: object) -> str:
    if isinstance(message, str):
        return message
    if not isinstance(message, dict):
        return ""
    content = message.get("content")
    if isinstance(content, str):
        return content
    if not isinstance(content, list):
        return ""
    parts: list[str] = []
    for block in content:
        if isinstance(block, str):
            parts.append(block)
        elif isinstance(block, dict) and block.get("type") == "text":
            value = block.get("text")
            if isinstance(value, str):
                parts.append(value)
    return " ".join(parts)


def last_texts(transcript: str | None) -> tuple[str, str]:
    """Return (last user text, last assistant text), ignoring tool blocks."""
    if not transcript:
        return "", ""
    path = Path(transcript)
    if not path.is_file():
        return "", ""
    last_user = ""
    last_assistant = ""
    last_prompt = ""
    for line in tail_bytes(path).splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            obj = json.loads(line)
        except Exception:
            continue
        kind = obj.get("type")
        if kind == "last-prompt":
            value = obj.get("lastPrompt")
            if isinstance(value, str) and value.strip():
                last_prompt = value
            continue
        if kind not in ("user", "assistant"):
            continue
        text = redact(compact(message_text(obj.get("message")), 4000))
        if not text:
            continue
        if kind == "user":
            last_user = text
        else:
            last_assistant = text
    if not last_user and last_prompt:
        last_user = redact(compact(last_prompt, 4000))
    return compact(last_user), compact(last_assistant)


def git_info(cwd: str) -> tuple[list[str], list[str]]:
    if not cwd or not Path(cwd).is_dir():
        return [], []
    try:
        out = subprocess.check_output(
            ["git", "-C", cwd, "status", "--short"],
            stderr=subprocess.DEVNULL,
            timeout=3,
            text=True,
        )
    except Exception:
        return [], []
    lines = [line for line in out.splitlines() if line.strip()][:20]
    files: list[str] = []
    for line in lines:
        rest = line[3:].strip() if len(line) > 3 else line.strip()
        if " -> " in rest:
            rest = rest.split(" -> ")[-1].strip()
        if rest and rest not in files:
            files.append(rest)
    return lines, files


@contextlib.contextmanager
def locked(path: Path):
    if fcntl is None:
        yield
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a+", encoding="utf-8") as handle:
        fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


def load_records(path: Path) -> list[dict]:
    if not path.is_file():
        return []
    records: list[dict] = []
    for line in path.read_text(encoding="utf-8", errors="ignore").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            value = json.loads(line)
        except Exception:
            continue
        if isinstance(value, dict):
            records.append(value)
    return records


def write_records(path: Path, records: list[dict], max_records: int) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if len(records) > max_records:
        overflow = records[:-max_records]
        archive = path.with_name(path.name + ".1")
        with archive.open("a", encoding="utf-8") as handle:
            for record in overflow:
                handle.write(json.dumps(record, ensure_ascii=False) + "\n")
        records = records[-max_records:]
    tmp = path.with_name(path.name + ".tmp")
    with tmp.open("w", encoding="utf-8") as handle:
        for record in records:
            handle.write(json.dumps(record, ensure_ascii=False) + "\n")
    os.replace(tmp, path)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--data-dir", default=str(DEFAULT_DATA_DIR))
    parser.add_argument("--max-records", type=int, default=200)
    parser.add_argument("--input", help="read hook JSON from a file instead of stdin")
    parser.add_argument("--transcript", help="override transcript_path (for testing)")
    parser.add_argument("--verbose", action="store_true")
    args = parser.parse_args()

    try:
        data = read_input(args.input)
        data_dir = Path(args.data_dir).resolve()
        data_dir.mkdir(parents=True, exist_ok=True)
        inbox = data_dir / INBOX_NAME
        cwd = str(data.get("cwd") or WORKSPACE)
        transcript = args.transcript or data.get("transcript_path")
        sid = str(data.get("session_id") or "")
        if not sid and not transcript:
            if args.verbose:
                print("skip: no session_id and no transcript", file=sys.stderr)
            return 0
        last_user, last_assistant = last_texts(transcript)
        git_status, files_changed = git_info(cwd)
        record = {
            "ts": now_iso(),
            "session_id": sid,
            "cwd": cwd,
            "reason": str(data.get("reason") or data.get("hook_event_name") or ""),
            "transcript": str(transcript or ""),
            "last_user": last_user,
            "last_assistant": last_assistant,
            "git_status": git_status,
            "files_changed": files_changed,
        }
        with locked(data_dir / ".inbox.lock"):
            records = load_records(inbox)
            sid = record["session_id"]
            if sid:
                for index in range(len(records) - 1, -1, -1):
                    if records[index].get("session_id") == sid:
                        records[index] = record
                        break
                else:
                    records.append(record)
            else:
                records.append(record)
            write_records(inbox, records, max(1, args.max_records))
        if args.verbose:
            print(f"captured {record['session_id'] or '(no session id)'} -> {inbox}")
    except Exception as exc:  # hook must never block session exit
        print(f"session-end-capture: {exc}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
