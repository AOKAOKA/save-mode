#!/usr/bin/env python3
"""存档模式维护入口：交接条余量、备份、记忆、会话索引/快照、预览、备份年龄。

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
import gzip
import hashlib
import json
import os
import re
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.dont_write_bytecode = True
sys.path.insert(0, str(HERE))
from save_mode_stdio import ensure_utf8_stdio
ensure_utf8_stdio()
from save_mode_state import workspace_root  # noqa: E402

MAX_BYTES = 12_000
MAX_LINES = 120
WARN_HEADROOM = 1_500
ENTRY_WARN_BYTES = 1_000
RESCUE_BYTES = 10_000
RESCUE_LINES = 100
RESCUE_TARGET = 9_000
SESSION_DB_WARN_MB = 300
ARCHIVE_WARN_COUNT = 200
ARCHIVE_WARN_MB = 100
SNAPSHOT_WARN_COUNT = 100
SNAPSHOT_WARN_MB = 500


def transcript_dir_for(ws: Path) -> Path:
    config = Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude").expanduser()
    slug = re.sub(r"[^a-zA-Z0-9-]", "-", str(ws))
    return config / "projects" / slug


def snapshot_transcripts(ws: Path, snapshot_dir: Path, *, dry_run: bool) -> tuple[int, int]:
    """Incrementally gzip live transcript jsonl files into a private snapshot dir.

    Returns (updated, unchanged). Snapshots whose source disappeared are kept.
    """
    source_dir = transcript_dir_for(ws)
    if not source_dir.is_dir():
        return 0, 0
    state_path = snapshot_dir / "snapshots.json"
    state: dict = {}
    if state_path.is_file() and not state_path.is_symlink():
        try:
            data = json.loads(state_path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                state = data
        except (OSError, ValueError):
            state = {}
    files = sorted(p for p in source_dir.glob("*.jsonl") if p.is_file() and not p.is_symlink())
    updated = unchanged = 0
    changed = False
    if not dry_run:
        snapshot_dir.mkdir(parents=True, mode=0o700, exist_ok=True)
        try:
            os.chmod(snapshot_dir, 0o700)
        except OSError:
            pass
    for path in files:
        info = path.stat()
        entry = state.get(path.name) if isinstance(state.get(path.name), dict) else None
        if entry and entry.get("size") == info.st_size and entry.get("mtime") == info.st_mtime:
            unchanged += 1
            continue
        if dry_run:
            updated += 1
            continue
        data = path.read_bytes()
        target = snapshot_dir / (path.name + ".gz")
        tmp = target.with_name(target.name + ".tmp")
        try:
            with gzip.open(tmp, "wb") as stream:
                stream.write(data)
            os.chmod(tmp, 0o600)
            os.replace(tmp, target)
        except BaseException:
            try:
                tmp.unlink()
            except OSError:
                pass
            raise
        state[path.name] = {
            "size": len(data),
            "mtime": info.st_mtime,
            "source_sha256": hashlib.sha256(data).hexdigest(),
            "snapshot": target.name,
            "snapshotted_at": dt.datetime.now(dt.timezone.utc).isoformat(),
        }
        updated += 1
        changed = True
    if changed:
        tmp_state = state_path.with_name(state_path.name + ".tmp")
        tmp_state.write_text(json.dumps(state, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        os.chmod(tmp_state, 0o600)
        os.replace(tmp_state, state_path)
    return updated, unchanged


def run(cmd: list[str], timeout: int = 180) -> tuple[int, str, str]:
    try:
        p = subprocess.run(cmd, capture_output=True, text=True,
                              encoding="utf-8", errors="replace", timeout=timeout)
        return p.returncode, p.stdout.strip(), p.stderr.strip()
    except subprocess.TimeoutExpired:
        label = next((str(item) for item in cmd if str(item).endswith(".py")), cmd[-1])
        return 124, "", f"超时：{label}"


def latest_backup(backup_dir: Path) -> Path | None:
    files = [p for pattern in ("*.tar.gz", "*.tgz") for p in backup_dir.glob(pattern) if p.is_file()]
    files.sort(key=lambda p: p.stat().st_mtime)
    return files[-1] if files else None


def mainline_entries(text: str) -> list[tuple[str, int]]:
    """Return (title, bytes) for each top-level 当前主线 entry block."""
    entries: list[tuple[str, int]] = []
    in_mainline = False
    block: list[str] = []

    def flush() -> None:
        if block:
            title = block[0].lstrip("- ").strip()[:60]
            entries.append((title, len("\n".join(block).encode("utf-8"))))
            block.clear()

    for line in text.splitlines():
        if line.startswith("## "):
            flush()
            in_mainline = line[3:].strip() == "当前主线"
            continue
        if not in_mainline:
            continue
        if line.startswith("- "):
            flush()
            block.append(line)
        elif block and (line.startswith((" ", "\t")) or not line.strip()):
            block.append(line)
    flush()
    return entries


def inspect_handoff(path: Path) -> tuple[int, int, list[str], list[str]]:
    data = path.read_bytes()
    text = data.decode("utf-8", "replace")
    size = len(data)
    line_count = len(text.splitlines())
    errors, warnings = [], []
    if size > MAX_BYTES:
        errors.append("交接条超过 12,000 字节，下一次保存会失败")
    elif MAX_BYTES - size < WARN_HEADROOM:
        warnings.append(f"交接条余量不足 {WARN_HEADROOM} B")
    if line_count > MAX_LINES:
        errors.append(f"交接条超过 {MAX_LINES} 行（当前 {line_count} 行），下一次保存会失败")
    for title, entry_bytes in mainline_entries(text):
        if entry_bytes > ENTRY_WARN_BYTES:
            warnings.append(
                f"主线条目过大（{entry_bytes} B > {ENTRY_WARN_BYTES} B）：{title}"
                "（建议压成 1–2 行 / ≤500 B + 指针）"
            )
    return size, line_count, errors, warnings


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
    parser.add_argument("--workspace", default=str(workspace_root(None)))
    parser.add_argument("--days", type=int, default=7, help="自动归档天数（配合 --archive）")
    parser.add_argument("--keep", type=int, default=50, help="保留的交接条版本数")
    parser.add_argument("--backup-dir", help="备份目录（默认 $SAVE_MODE_BACKUP_DIR 或 <workspace>/backups）")
    parser.add_argument("--backup-tool", help="生成备份的 Python 脚本（默认 <workspace>/assistant/tools/save-mode-backup.py）")
    parser.add_argument("--backup-max-age", type=int, default=7, help="备份超过多少天提醒")
    parser.add_argument("--session-index", action="store_true", help="即使索引库尚不存在也创建会话索引")
    parser.add_argument("--skip-session-index", action="store_true", help="跳过会话索引增量更新")
    parser.add_argument("--skip-session-snapshots", action="store_true",
                        help="跳过把现存会话 jsonl 增量快照到 assistant/.hooks/session-snapshots/")
    parser.add_argument("--archive", action="store_true", help="运行交接条自动归档")
    parser.add_argument("--backup", action="store_true", help="调用备份工具生成新备份（默认仅本地）")
    parser.add_argument("--backup-keep", type=int, default=None,
                        help="透传 --keep 给备份工具（默认由备份工具决定，本项目备份工具默认 5）")
    parser.add_argument("--r2-upload", "--upload-r2", dest="r2_upload", action="store_true", default=None,
                        help="生成备份时透传 --r2-upload 上传到 R2（默认不上传）")
    parser.add_argument("--no-r2-upload", dest="r2_upload", action="store_false", default=None,
                        help="生成备份时显式透传 --no-r2-upload 关闭上传")
    parser.add_argument("--mainline-days", type=int, default=14, help="交接条主线归档截止天数（透传 handoff-archive.py）")
    parser.add_argument("--archive-max-bytes", type=int, default=0, help="交接条归档后目标字节上限（0 关闭；透传 handoff-archive.py）")
    parser.add_argument("--dry-run", action="store_true", help="只预览，不删除版本、不更新索引、不执行备份")
    args = parser.parse_args()

    ws = Path(args.workspace).resolve()
    handoff = ws / "assistant" / "HANDOFF.md"
    backup_dir = resolve_backup_dir(ws, args.backup_dir)
    errors = []
    warnings = []

    print("== 存档模式维护 ==")

    # 1. 交接条
    handoff_bytes = 0
    handoff_lines = 0
    handoff_errors: list[str] = []
    handoff_warnings: list[str] = []
    if handoff.is_file():
        handoff_bytes, handoff_lines, handoff_errors, handoff_warnings = inspect_handoff(handoff)
        print(f"交接条：{handoff_lines} 行 / {handoff_bytes} B，余量 {MAX_BYTES - handoff_bytes} B")
    else:
        handoff_errors.append(f"交接条不存在：{handoff}")

    # 2. 自动归档
    if args.archive:
        archive_cmd = [sys.executable, "-I", str(HERE / "handoff-archive.py"),
                       "--workspace", str(ws), "--days", str(args.days),
                       "--include-mainline", "--mainline-days", str(args.mainline_days)]
        effective_max_bytes = args.archive_max_bytes
        if handoff.is_file() and (handoff_bytes > RESCUE_BYTES or handoff_lines > RESCUE_LINES):
            if effective_max_bytes <= 0 or effective_max_bytes > RESCUE_TARGET:
                effective_max_bytes = RESCUE_TARGET
        if effective_max_bytes > 0:
            archive_cmd.extend(["--max-bytes", str(effective_max_bytes)])
        if args.dry_run:
            archive_cmd.append("--dry-run")
        rc, out, err = run(archive_cmd)
        print(f"自动归档：rc={rc} {out or err}")
        if rc != 0:
            warnings.append(f"自动归档失败（rc={rc}）：{out or err}".strip())
        if handoff.is_file():
            new_bytes, new_lines, handoff_errors, handoff_warnings = inspect_handoff(handoff)
            if (new_bytes, new_lines) != (handoff_bytes, handoff_lines):
                print(f"交接条（归档后）：{new_lines} 行 / {new_bytes} B，余量 {MAX_BYTES - new_bytes} B")
            handoff_bytes, handoff_lines = new_bytes, new_lines
    errors.extend(handoff_errors)
    warnings.extend(handoff_warnings)

    # 3. 备份清理
    prune_cmd = [sys.executable, "-I", str(HERE / "handoff-prune.py"),
                 "--dir", str(ws / "assistant" / ".hooks" / "handoff-store" / "HANDOFF.md"),
                 "--keep", str(args.keep), "--verbose"]
    if args.dry_run:
        prune_cmd.append("--dry-run")
    rc, out, err = run(prune_cmd)
    print(f"备份清理：{out or err}")
    if rc != 0:
        warnings.append(f"备份清理失败（rc={rc}）：{out or err}".strip())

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
    if rc != 0:
        warnings.append(f"记忆索引同步失败（rc={rc}）：{out or err}".strip())

    # 6. 会话索引（增量；库存在或显式开启时）
    index_db = ws / "assistant" / ".hooks" / "sessions.db"
    index_size_before = index_db.stat().st_size if index_db.is_file() else 0
    if args.skip_session_index:
        print("会话索引：已跳过")
    elif args.session_index or index_db.is_file():
        if args.dry_run:
            print("[dry-run] 将更新会话索引")
        else:
            rc, out, err = run([sys.executable, "-I", str(HERE / "session-index.py"),
                                "--workspace", str(ws)], timeout=300)
            print(out or err or "会话索引：无输出")
            if rc != 0:
                warnings.append("会话索引更新失败")
    else:
        print("会话索引：未启用（先运行 hooks/session-index.py）")
    if index_db.is_file():
        index_size_after = index_db.stat().st_size
        if index_size_before and index_size_after != index_size_before:
            print(f"会话索引体积：{index_size_before / 1024 / 1024:.1f} → "
                  f"{index_size_after / 1024 / 1024:.1f} MB")
        size_mb = index_size_after / 1024 / 1024
        if size_mb > SESSION_DB_WARN_MB:
            warnings.append(
                f"会话索引 {size_mb:.1f} MB 超过 {SESSION_DB_WARN_MB} MB，"
                "可用 session-index.py --rebuild --max-tool-chars 2048 --max-text-chars 4096 重建，"
                "或用 --prune-older-than DAYS --archive-missing 清理过旧消息（先归档再删）"
            )
    archive_dir = ws / "assistant" / ".hooks" / "session-archive"
    if archive_dir.is_dir():
        archives = sorted(p for p in archive_dir.glob("*.jsonl.gz") if p.is_file() and not p.is_symlink())
        if archives:
            archive_mb = sum(p.stat().st_size for p in archives) / 1024 / 1024
            print(f"会话归档：{len(archives)} 个文件，{archive_mb:.1f} MB")
            if len(archives) > ARCHIVE_WARN_COUNT or archive_mb > ARCHIVE_WARN_MB:
                warnings.append(
                    f"会话归档 {len(archives)} 个 / {archive_mb:.1f} MB 超过提醒阈值"
                    f"（{ARCHIVE_WARN_COUNT} 个 / {ARCHIVE_WARN_MB} MB），可检查/清理旧归档"
                )

    # 6b. 会话 jsonl 快照（ccc 可能清理旧 jsonl 时保留原始副本）
    snapshot_dir = ws / "assistant" / ".hooks" / "session-snapshots"
    if args.skip_session_snapshots:
        print("会话快照：已跳过")
    else:
        updated, unchanged = snapshot_transcripts(ws, snapshot_dir, dry_run=args.dry_run)
        if args.dry_run:
            print(f"[dry-run] 会话快照：将更新 {updated} 个 jsonl（未变 {unchanged}）")
        else:
            print(f"会话快照：更新 {updated} 个 jsonl，未变 {unchanged} 个")
        if snapshot_dir.is_dir():
            snaps = sorted(p for p in snapshot_dir.glob("*.jsonl.gz")
                           if p.is_file() and not p.is_symlink())
            if snaps:
                snap_mb = sum(p.stat().st_size for p in snaps) / 1024 / 1024
                print(f"会话快照：{len(snaps)} 个文件，{snap_mb:.1f} MB")
                if len(snaps) > SNAPSHOT_WARN_COUNT or snap_mb > SNAPSHOT_WARN_MB:
                    warnings.append(
                        f"会话快照 {len(snaps)} 个 / {snap_mb:.1f} MB 超过提醒阈值"
                        f"（{SNAPSHOT_WARN_COUNT} 个 / {SNAPSHOT_WARN_MB} MB）"
                    )

    # 7. 预览
    rc, out, err = run([sys.executable, "-I", str(HERE / "session-start-context.py"),
                        "--workspace", str(ws)])
    print(f"会话预览：{out or err or '无待阅'}")

    # 8. 备份年龄 / 生成
    if args.backup:
        if args.dry_run:
            print("[dry-run] 将执行备份脚本")
        else:
            tool = Path(args.backup_tool) if args.backup_tool else ws / "assistant" / "tools" / "save-mode-backup.py"
            if not tool.is_file():
                warnings.append(f"未找到备份工具：{tool}（用 --backup-tool 指定）")
            else:
                backup_cmd = [sys.executable, "-I", str(tool),
                              "--workspace", str(ws), "--out", str(backup_dir)]
                if args.backup_keep is not None:
                    backup_cmd.extend(["--keep", str(args.backup_keep)])
                if args.r2_upload is True:
                    backup_cmd.append("--r2-upload")
                elif args.r2_upload is False:
                    backup_cmd.append("--no-r2-upload")
                rc, out, err = run(backup_cmd, timeout=300)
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
