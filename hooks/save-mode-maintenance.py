#!/usr/bin/env python3
"""存档模式维护入口：交接条余量、备份、记忆、会话索引、预览、备份年龄。

不绑定任何具体备份服务：`--backup` 调用 `--backup-tool` 指定的 Python 脚本，
默认查找 `<workspace>/assistant/tools/save-mode-backup.py`；找不到时只提醒，
不影响其余检查。备份目录默认 `$SAVE_MODE_BACKUP_DIR`，否则 `<workspace>/backups`。

会话索引默认只在 `assistant/.hooks/sessions.db` 已存在时增量更新；首次使用先运行
`python3 -I hooks/session-index.py`，或用 `--session-index` 显式创建。

用法：
    python3 -I hooks/save-mode-maintenance.py
    python3 -I hooks/save-mode-maintenance.py --archive
    python3 -I hooks/save-mode-maintenance.py --backup --backup-tool tools/backup.py
    python3 -I hooks/save-mode-maintenance.py --session-index
"""

from __future__ import annotations

import argparse
import datetime as dt
import os
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
MAX_BYTES = 12_000
WARN_HEADROOM = 500
SESSION_DB_WARN_MB = 300


def run(cmd: list[str], timeout: int = 180) -> tuple[int, str, str]:
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        return p.returncode, p.stdout.strip(), p.stderr.strip()
    except subprocess.TimeoutExpired:
        return 124, "", f"超时：{cmd[1]}"


def latest_backup(backup_dir: Path) -> Path | None:
    files = [p for pattern in ("*.tar.gz", "*.tgz") for p in backup_dir.glob(pattern) if p.is_file()]
    files.sort(key=lambda p: p.stat().st_mtime)
    return files[-1] if files else None


def resolve_backup_dir(ws: Path, explicit: str | None) -> Path:
    """备份目录顺序：--backup-dir > $SAVE_MODE_BACKUP_DIR > assistant/.hooks/backup-dir 标记 > <workspace>/backups。"""
    if explicit:
        return Path(explicit)
    env = os.environ.get("SAVE_MODE_BACKUP_DIR")
    if env:
        return Path(env)
    try:
        text = (ws / "assistant" / ".hooks" / "backup-dir").read_text(encoding="utf-8").strip()
        if text:
            return Path(text)
    except OSError:
        pass
    return ws / "backups"


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--workspace", default=str(HERE.parent))
    parser.add_argument("--days", type=int, default=7, help="自动归档天数（配合 --archive）")
    parser.add_argument("--keep", type=int, default=50, help="保留的交接条版本数")
    parser.add_argument("--backup-dir", help="备份目录（默认 $SAVE_MODE_BACKUP_DIR 或 <workspace>/backups）")
    parser.add_argument("--backup-tool", help="生成备份的 Python 脚本（默认 <workspace>/assistant/tools/save-mode-backup.py）")
    parser.add_argument("--backup-max-age", type=int, default=7, help="备份超过多少天提醒")
    parser.add_argument("--session-index", action="store_true", help="即使索引库尚不存在也创建会话索引")
    parser.add_argument("--skip-session-index", action="store_true", help="跳过会话索引增量更新")
    parser.add_argument("--archive", action="store_true", help="运行交接条自动归档")
    parser.add_argument("--backup", action="store_true", help="调用备份工具生成新备份")
    args = parser.parse_args()

    ws = Path(args.workspace).resolve()
    handoff = ws / "assistant" / "HANDOFF.md"
    backup_dir = resolve_backup_dir(ws, args.backup_dir)
    errors = []
    warnings = []

    print("== 存档模式维护 ==")

    # 1. 交接条
    if handoff.is_file():
        data = handoff.read_bytes()
        lines = data.decode("utf-8", "replace").splitlines()
        headroom = MAX_BYTES - len(data)
        print(f"交接条：{len(lines)} 行 / {len(data)} B，余量 {headroom} B")
        if len(data) > MAX_BYTES:
            errors.append("交接条超过 12KB，下一次保存会失败")
        elif headroom < WARN_HEADROOM:
            warnings.append(f"交接条余量不足 {WARN_HEADROOM} B")
    else:
        errors.append(f"交接条不存在：{handoff}")

    # 2. 自动归档
    if args.archive:
        rc, out, err = run([sys.executable, "-I", str(HERE / "handoff-archive.py"),
                            "--workspace", str(ws), "--days", str(args.days), "--include-mainline"])
        print(f"自动归档：rc={rc} {out or err}")

    # 3. 备份清理
    rc, out, err = run([sys.executable, "-I", str(HERE / "handoff-prune.py"),
                        "--dir", str(ws / "assistant" / ".hooks" / "handoff-store" / "HANDOFF.md"),
                        "--keep", str(args.keep), "--verbose"])
    print(f"备份清理：{out or err}")

    # 4. 记忆巡检
    rc, out, err = run([sys.executable, "-I", str(HERE / "memory-lint.py"),
                        "--workspace", str(ws), "--verbose", "--strict"])
    print(out or err or "记忆巡检：无输出")
    if rc != 0:
        errors.append("记忆巡检发现结构错误")

    # 5. 索引
    rc, out, err = run([sys.executable, "-I", str(HERE / "memory-index-sync.py"),
                        "--workspace", str(ws), "--dry-run"])
    print(f"索引同步：{out or err}")

    # 6. 会话索引（增量；库存在或显式开启时）
    index_db = ws / "assistant" / ".hooks" / "sessions.db"
    if args.skip_session_index:
        print("会话索引：已跳过")
    elif args.session_index or index_db.is_file():
        rc, out, err = run([sys.executable, "-I", str(HERE / "session-index.py"),
                            "--workspace", str(ws)], timeout=300)
        print(out or err or "会话索引：无输出")
        if rc != 0:
            warnings.append("会话索引更新失败")
    else:
        print("会话索引：未启用（先运行 hooks/session-index.py）")
    if index_db.is_file():
        size_mb = index_db.stat().st_size / 1024 / 1024
        if size_mb > SESSION_DB_WARN_MB:
            warnings.append(
                f"会话索引 {size_mb:.1f} MB 超过 {SESSION_DB_WARN_MB} MB，"
                "可用 session-index.py --rebuild --max-tool-chars 2048 --max-text-chars 4096 重建，"
                "或用 --prune-older-than DAYS 清理过旧消息"
            )

    # 7. 预览
    rc, out, err = run([sys.executable, "-I", str(HERE / "session-start-context.py"),
                        "--workspace", str(ws)])
    print(f"会话预览：{out or err or '无待阅'}")

    # 8. 备份年龄 / 生成
    if args.backup:
        tool = Path(args.backup_tool) if args.backup_tool else ws / "assistant" / "tools" / "save-mode-backup.py"
        if not tool.is_file():
            warnings.append(f"未找到备份工具：{tool}（用 --backup-tool 指定）")
        else:
            rc, out, err = run([sys.executable, "-I", str(tool),
                                "--workspace", str(ws), "--out", str(backup_dir)], timeout=300)
            print(f"生成备份：{out or err}")
            if rc != 0:
                errors.append("备份生成失败")
    latest = latest_backup(backup_dir)
    if latest is None:
        warnings.append("没有找到存档模式备份")
        print("备份：无")
    else:
        age = (dt.datetime.now() - dt.datetime.fromtimestamp(latest.stat().st_mtime)).days
        print(f"备份：{latest.name}，{age} 天前")
        if age > args.backup_max_age:
            warnings.append(f"备份已 {age} 天未更新")

    if warnings:
        print("提醒：")
        for w in warnings:
            print(f"  - {w}")
    if errors:
        print("错误：")
        for e in errors:
            print(f"  - {e}")
        return 1
    print("结果：OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
