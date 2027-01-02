#!/usr/bin/env python3
"""Stop hook: remind once per explicit continuation turn without blocking replies."""

import argparse
import hashlib
import json
import os
import re
import shlex
import sys
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.dont_write_bytecode = True
sys.path.insert(0, str(HERE))
from save_mode_stdio import ensure_utf8_stdio
ensure_utf8_stdio()
from save_mode_state import lock, read_rows, workspace_root, write_rows
from save_mode_transcript import blocks, current_turn, text_of

STORE = HERE / "handoff-store.py"
REVISION = re.compile(r"[0-9a-f]{64}-[0-9a-f]{24}")
STANDALONE = {"继续", "接着做", "读档", "continue", "resume", "/resume"}
CONTINUATION = re.compile(
    r"(?:(?:继续|接着|续接)(?:做|处理)?[ \t]*(?:上次|上回|上一轮)[^\n]{0,100}"
    r"|从(?:上次|上回|上一轮)继续[^\n]{0,100}|按交接条继续[^\n]{0,100}|读档继续[^\n]{0,100}"
    r"|(?:continue|resume) (?:where we left off|the previous (?:task|session))(?:[:：][^\n]{0,100})?)",
    re.IGNORECASE,
)


def is_continuation(text):
    text = text.strip()
    if text.endswith(("？", "?")):
        return False
    text = text.rstrip("。！.!").casefold()
    return text in STANDALONE or CONTINUATION.fullmatch(text) is not None


def store_action(command, cwd, handoff):
    """Match the documented standalone command, not arbitrary shell writes."""
    if not isinstance(command, str) or "\n" in command:
        return None
    try:
        lexer = shlex.shlex(command, posix=True, punctuation_chars=True)
        lexer.whitespace_split = True
        lexer.commenters = ""
        args = list(lexer)
        if any(re.fullmatch(r"[();<>|&]+", arg) for arg in args):
            return None
        if (len(args) < 4 or Path(args[0]).name not in {"python", "python3", Path(sys.executable).name}
                or args[1] != "-I" or (cwd / args[2]).resolve() != STORE):
            return None
        rest, options = args[3:], {}
        while len(rest) >= 3 and rest[0] in {"--handoff", "--workspace"}:
            options[rest[0]] = cwd / rest[1]
            rest = rest[2:]
        target = options.get("--handoff") or workspace_root(options.get("--workspace")) / "assistant" / "HANDOFF.md"
        if target.resolve() != handoff:
            return None
        if rest == ["read"]:
            return "read"
        if len(rest) == 5 and rest[1] == "--expect" and (rest[0], rest[3]) in {
            ("save", "--from"), ("restore", "--version"),
        }:
            return rest[0]
    except (OSError, RuntimeError, ValueError):
        pass
    return None


def evidence(rows, handoff, cwd):
    pending = {}
    read, writeback = False, None
    for row in rows:
        row_cwd = Path(row.get("cwd") or cwd)
        if row["type"] == "assistant":
            for block in blocks(row):
                tool_id, args = block.get("id"), block.get("input")
                if block.get("type") != "tool_use" or not isinstance(tool_id, str) or not isinstance(args, dict):
                    continue
                if block.get("name") == "Read":
                    name = args.get("file_path")
                    if isinstance(name, str) and name and (row_cwd / name).resolve() == handoff:
                        pending[tool_id] = "tool-read"
                elif block.get("name") == "Bash":
                    action = store_action(args.get("command"), row_cwd, handoff)
                    if action:
                        pending[tool_id] = action
        else:
            for block in blocks(row):
                key = block.get("tool_use_id")
                if block.get("type") != "tool_result" or not isinstance(key, str):
                    continue
                action = pending.pop(key, None)
                if action is None or block.get("is_error"):
                    continue
                text = text_of(block.get("content"))
                if not text:
                    continue
                if action == "tool-read":
                    details = row.get("toolUseResult")
                    file = details.get("file") if isinstance(details, dict) else None
                    if isinstance(file, dict) and (file.get("numLines") == 0 or (
                        "content" in file and not text_of(file["content"])
                    )):
                        continue
                    read = True
                    continue
                header, _, body = text.partition("\n")
                try:
                    receipt = json.loads(header)
                except ValueError:
                    continue
                if not (isinstance(receipt, dict) and receipt.get("save_mode") == action
                        and receipt.get("path") == str(handoff) and isinstance(receipt.get("revision"), str)
                        and REVISION.fullmatch(receipt["revision"])):
                    continue
                result = receipt.get("result")
                if action == "read" and result == "read" and body.strip():
                    read = True
                elif action in {"save", "restore"} and result in {"saved", "unchanged"}:
                    if result == "saved":
                        writeback = "restored" if action == "restore" else "saved"
                    elif not writeback:
                        writeback = "unchanged"
    return read, writeback


def record_check(path, session, turn, *, resume, read, writeback, stop_active):
    with lock(path.with_suffix(".lock")):
        rows = read_rows(path)
        old = next((row for row in reversed(rows) if row.get("turn") == turn), {})
        read = read or bool(old.get("read"))
        writeback = writeback or old.get("writeback")
        reminded = bool(old.get("reminded"))
        notify = resume and not (read or reminded or stop_active)
        if old and not notify and (read, writeback) == (old.get("read"), old.get("writeback")):
            return False
        rows = [row for row in rows if row.get("turn") != turn]
        rows.append({
            "ts": datetime.now().astimezone().isoformat(timespec="seconds"),
            "session_id": session, "turn": turn, "continuation": resume,
            "read": read, "writeback": writeback, "reminded": reminded or notify,
        })
        write_rows(path, rows[-200:])
    return notify


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workspace", type=Path)
    parser.add_argument("--handoff", type=Path)
    parser.add_argument("--state-dir", type=Path)
    parser.add_argument("--verbose", action="store_true")
    args = parser.parse_args()
    if os.environ.get("SAVE_MODE_PROTOCOL_CHECK", "").lower() in {"0", "off", "false", "no"}:
        return 0
    try:
        event = json.load(sys.stdin)
        transcript, session = event.get("transcript_path"), event.get("session_id")
        workspace = workspace_root(args.workspace)
        handoff = (args.handoff or workspace / "assistant" / "HANDOFF.md").resolve()
        if not (transcript and isinstance(session, str) and session and handoff.is_file()):
            return 0
        user, following = current_turn(transcript)
        if user is None:
            return 0  # No confirmed turn boundary; avoid a false reminder.
        prompt_text = text_of(user["message"].get("content"))
        turn_id = user.get("uuid")
        if not isinstance(turn_id, str) or not turn_id:
            turn_id = hashlib.sha256(prompt_text.encode("utf-8")).hexdigest()
        resume = is_continuation(prompt_text)
        read, written = evidence(following, handoff, Path(event.get("cwd") or workspace))
        if not (resume or read or written):
            return 0
        turn = hashlib.sha256(f"{session}\0{turn_id}".encode()).hexdigest()
        log = (args.state_dir or workspace / "assistant" / ".hooks") / "protocol" / "checks.jsonl"
        if record_check(log, session, turn, resume=resume, read=read, writeback=written,
                        stop_active=event.get("stop_hook_active")):
            print(json.dumps({
                "systemMessage": f"本轮是续接请求，但未确认已读交接条。继续前请先读取 {handoff}。 "
                                 f"This turn asked to resume, but no handoff read was confirmed: {handoff}",
            }, ensure_ascii=False))
    except (AttributeError, OSError, RuntimeError, TypeError, ValueError) as exc:
        if args.verbose:
            print(f"protocol-check: {exc}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
