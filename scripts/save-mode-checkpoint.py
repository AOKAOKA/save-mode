#!/usr/bin/env python3
"""一键存档：更新 HANDOFF 时间、最近存档摘要并版本化保存。"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import random
import re
import subprocess
import sys
import tempfile
import time
from pathlib import Path as _SMPath
sys.path.insert(0, str(_SMPath(__file__).resolve().parent))
from save_mode_stdio import ensure_utf8_stdio
ensure_utf8_stdio()
from pathlib import Path

HERE = Path(__file__).resolve().parent
STORE = HERE / "handoff-store.py"
MAX_RECENT = 5
MAX_ATTEMPTS = 12
MAX_DRAFT_BYTES = 1024 * 1024


def is_retryable(rc: int, stderr: str) -> bool:
    # handoff-store exits 3 on revision conflict / concurrent change while reading;
    # lock busy raises TimeoutError (an OSError subclass) which exits 1.
    return rc == 3 or (rc == 1 and "Save Mode lock busy" in stderr)


def backoff(attempt: int) -> None:
    time.sleep(min(1.5, 0.05 * (2 ** min(attempt, 5))) + random.uniform(0.0, 0.05))


def write_private(path: Path, text: str) -> None:
    data = text.encode("utf-8")
    fd, tmp = tempfile.mkstemp(prefix=".checkpoint-draft-", dir=path.parent)
    tmp_path = Path(tmp)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(data)
            stream.flush()
        os.chmod(tmp_path, 0o600)
        os.replace(tmp_path, path)
    except BaseException:
        tmp_path.unlink(missing_ok=True)
        raise


def run(args: list[str]) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, "-I", str(STORE), *args], capture_output=True, text=True,
                          encoding="utf-8", errors="replace")


def split_receipt(output: str) -> tuple[dict, str]:
    header, _, body = output.partition("\n")
    return json.loads(header), body


def update_recent(text: str, entry: str) -> str:
    lines = text.splitlines()
    start = next((i for i, line in enumerate(lines) if line.strip() == "## 最近存档"), None)
    if start is None:
        insert_at = next((i for i, line in enumerate(lines) if line.strip().startswith("## ")), len(lines))
        block = ["## 最近存档", "", entry, ""]
        return "\n".join(lines[:insert_at] + block + lines[insert_at:]) + "\n"
    end = next((i for i in range(start + 1, len(lines)) if lines[i].startswith("## ")), len(lines))
    previous = [line for line in lines[start + 1:end] if line.strip().startswith("- ")]
    block = ["## 最近存档", "", entry, *previous[:MAX_RECENT - 1], ""]
    return "\n".join(lines[:start] + block + lines[end:]) + "\n"


def main() -> int:
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--summary", required=True, help="一句话结论/下一步")
    parser.add_argument("--workspace", type=Path)
    args = parser.parse_args()
    summary = " ".join(args.summary.strip().split())
    if not summary:
        print("摘要不能为空", file=sys.stderr)
        return 1
    workspace = (args.workspace.resolve() if args.workspace else HERE.parent)
    workspace_args = ["--workspace", str(workspace)]
    hooks_dir = workspace / "assistant" / ".hooks"
    hooks_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    fd, draft_name = tempfile.mkstemp(prefix="checkpoint-draft-", suffix=".md", dir=str(hooks_dir))
    os.close(fd)
    draft = Path(draft_name)
    last_err = ""
    try:
        os.chmod(draft, 0o600)
        for attempt in range(MAX_ATTEMPTS):
            if attempt:
                backoff(attempt)
            read = run([*workspace_args, "read"])
            if read.returncode != 0:
                last_err = read.stderr or read.stdout
                if is_retryable(read.returncode, last_err):
                    continue
                break
            receipt, text = split_receipt(read.stdout)
            if receipt.get("result") != "read" or not text.strip():
                print("HANDOFF 不存在或为空", file=sys.stderr)
                return 1
            now = dt.datetime.now().astimezone()
            text, replacements = re.subn(r"最后更新：[^\n]*", f"最后更新：{now:%Y-%m-%d %H:%M}", text, count=1)
            if replacements == 0:
                lines = text.splitlines()
                lines.insert(1 if lines else 0, f"最后更新：{now:%Y-%m-%d %H:%M}")
                text = "\n".join(lines) + "\n"
            text = update_recent(text, f"- {now:%Y-%m-%d %H:%M} {summary}")
            if len(text.encode("utf-8")) > MAX_DRAFT_BYTES:
                print("HANDOFF 草稿过大", file=sys.stderr)
                return 1
            write_private(draft, text)
            saved = run([*workspace_args, "save", "--expect", receipt["revision"], "--from", str(draft)])
            if saved.returncode == 0:
                print(saved.stdout.splitlines()[0])
                return 0
            last_err = saved.stderr or saved.stdout
            if not is_retryable(saved.returncode, last_err):
                break
        print(f"并发存档冲突重试 {MAX_ATTEMPTS} 次后仍未成功：{last_err}", file=sys.stderr)
        return 1
    finally:
        draft.unlink(missing_ok=True)


if __name__ == "__main__":
    raise SystemExit(main())
