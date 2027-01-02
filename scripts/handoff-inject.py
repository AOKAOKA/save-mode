#!/usr/bin/env python3
"""把 HANDOFF 注入上下文，带硬上限（行数 + UTF-8 字节数）。

用法：
    python3 -I handoff-inject.py --file HANDOFF.md [--max-lines 120] [--max-bytes 12000]

- 文件不存在或读不了：静默退出 0。
- 先按行截断，再按字节截断；字节截断落在多字节字符中间时丢弃残片，
  保证输出始终是合法 UTF-8。
- 被截断时在末尾追加一行提示，方便模型知道后面还有内容。
"""

import argparse
import sys
import sys as _sm_sys, os as _sm_os
_sm_dir = _sm_os.path.dirname(_sm_os.path.abspath(__file__))
if _sm_dir not in _sm_sys.path:
    _sm_sys.path.insert(0, _sm_dir)
from save_mode_stdio import ensure_utf8_stdio
ensure_utf8_stdio()


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--file", required=True)
    parser.add_argument("--max-lines", type=int, default=120)
    parser.add_argument("--max-bytes", type=int, default=12000)
    args = parser.parse_args()

    try:
        with open(args.file, "rb") as fh:
            raw = fh.read()
    except OSError:
        return 0

    truncated = False

    if args.max_lines > 0:
        lines = raw.splitlines()
        if len(lines) > args.max_lines:
            raw = b"\n".join(lines[: args.max_lines])
            truncated = True

    if args.max_bytes > 0 and len(raw) > args.max_bytes:
        raw = raw[: args.max_bytes]
        truncated = True

    text = raw.decode("utf-8", errors="ignore")
    if truncated:
        if not text.endswith("\n"):
            text += "\n"
        text += (
            f"\n[HANDOFF 已截断：只显示前 {args.max_lines} 行 / "
            f"{args.max_bytes} 字节；完整内容见 {args.file}]\n"
        )
    sys.stdout.write(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
