"""Bounded, read-only view of the latest actual user turn in Claude JSONL."""

import hashlib
import json
import os
import re
import stat
from pathlib import Path

TAIL_BYTES = 2 * 1024 * 1024
INTERNAL = re.compile(
    r"<(system-reminder|local-command-caveat|local-command-stdout|command-name|command-message|command-args)>"
    r".*?(?:</\1\s*>|\Z)", re.IGNORECASE | re.DOTALL,
)


def primary(row, role):
    return (
        row.get("type") == role
        and isinstance(row.get("message"), dict)
        and row["message"].get("role") == role
        and not any(row.get(flag) for flag in (
            "isSidechain", "isMeta", "isCompactSummary", "isVisibleInTranscriptOnly",
        ))
    )


def blocks(row):
    content = row["message"].get("content")
    return [block for block in content if isinstance(block, dict)] if isinstance(content, list) else []


def text_of(content):
    if isinstance(content, str):
        return INTERNAL.sub("", content).strip()
    if not isinstance(content, list):
        return ""
    return "\n".join(
        text_of(block.get("text")) for block in content
        if isinstance(block, dict) and block.get("type") == "text"
    ).strip()


def is_user_prompt(row):
    if not primary(row, "user"):
        return False
    parts = blocks(row)
    if any(p.get("type") == "tool_result" for p in parts):
        return False
    return bool(text_of(row["message"].get("content"))) or any(
        p.get("type") in {"image", "document"} for p in parts
    )


def current_turn(path):
    path = Path(path)
    user, following = None, []
    prompt_text, prompt_following = None, []
    prompt_id = None
    fd = os.open(path, os.O_RDONLY | getattr(os, "O_NONBLOCK", 0))
    with os.fdopen(fd, "rb") as stream:
        info = os.fstat(stream.fileno())
        if not stat.S_ISREG(info.st_mode):
            return user, following
        offset = max(0, info.st_size - TAIL_BYTES)
        discard_prefix = False
        if offset:
            stream.seek(offset - 1)
            discard_prefix = stream.read(1) != b"\n"
        data = stream.read(TAIL_BYTES)
    if discard_prefix:
        skipped, sep, data = data.partition(b"\n")
        offset += len(skipped) + len(sep)
    line_start = 0
    for raw in data.split(b"\n"):
        line_offset = offset + line_start
        line_start += len(raw) + 1
        try:
            row = json.loads(raw)
        except (UnicodeError, ValueError):
            continue
        if not isinstance(row, dict):
            continue
        kind = row.get("type")
        if kind == "last-prompt":
            # Some hosts (ccc) record the actual user prompt as a last-prompt
            # row; tool output can push the primary user row out of the tail.
            value = row.get("lastPrompt")
            if isinstance(value, str) and value.strip():
                prompt_text = value
                prompt_following = []
                row_id = row.get("uuid") or row.get("timestamp") or f"{line_offset}:{hashlib.sha256(raw).hexdigest()}"
                prompt_id = f"last-prompt:{row_id}"
            continue
        if kind == "system" and row.get("subtype") == "compact_boundary":
            # Old reads might have been removed from the active context.
            user, following = None, []
            prompt_text, prompt_following, prompt_id = None, [], None
            continue
        if kind not in {"assistant", "user"}:
            continue
        if is_user_prompt(row):
            user, following = row, []
        elif user is not None and primary(row, kind):
            following.append(row)
        elif prompt_text is not None and primary(row, kind):
            prompt_following.append(row)
    if user is None and prompt_text is not None:
        user = {
            "type": "user",
            "uuid": prompt_id,
            "message": {"role": "user", "content": [{"type": "text", "text": prompt_text}]},
        }
        following = prompt_following
    return user, following