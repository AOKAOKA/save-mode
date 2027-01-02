#!/usr/bin/env python3
"""从存档模式全量备份恢复工作区、记忆、凭据和会话进度。

默认只恢复文件，不覆盖目标 home 中的凭据；环境文件暂存到
<workspace>/restored-environment/。显式 --merge-environment --home 才写回 home。
"""

from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import os
import re
import shutil
import stat
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from save_mode_fs import (atomic_copy, atomic_write, ensure_no_symlink_components,
                          is_plain_file, is_reparse_point, unlink_plain_file)

TOP_LEVEL_DOCS = {
    "START-HERE.md", "RESTORE.md", "PROGRESS-SNAPSHOT.md",
    "CREDENTIALS-INDEX.md", "manifest.json",
}
WINDOWS_ABS = re.compile(r"^[A-Za-z]:[\\/]")
CONTROL = re.compile(r"[\x00-\x1f\x7f]")


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def safe_rel(value: str) -> Path:
    if not isinstance(value, str) or not value or CONTROL.search(value):
        raise ValueError(f"manifest 路径无效：{value!r}")
    if value.startswith(("\\\\", "//")) or WINDOWS_ABS.match(value):
        raise ValueError(f"manifest 路径不能是绝对路径：{value}")
    rel = Path(value)
    if rel.is_absolute() or not rel.parts or any(part in {"..", "."} for part in rel.parts):
        raise ValueError(f"manifest 路径越界：{value}")
    return rel


def normalized_mode(item: dict) -> int:
    mode = item.get("mode", 0o600)
    if not isinstance(mode, int) or isinstance(mode, bool) or not 0 <= mode <= 0o777:
        raise ValueError(f"manifest 权限无效：{item.get('path')}")
    return 0o700 if mode & 0o111 else 0o600


def workspace_aliases(manifest: dict) -> list[str]:
    raw = manifest.get("source_workspace_aliases")
    if raw is None:
        raw = [manifest.get("source_workspace")]
    if not isinstance(raw, list) or any(not isinstance(item, str) for item in raw):
        raise ValueError("manifest source_workspace_aliases 必须是字符串列表")
    cleaned = []
    for item in raw:
        if not item or item in {".", "/"} or CONTROL.search(item):
            raise ValueError("manifest 来源工作区别名无效")
        if not (Path(item).is_absolute() or WINDOWS_ABS.match(item)):
            raise ValueError(f"manifest 来源工作区不是绝对路径：{item}")
        cleaned.append(item)
    return sorted(set(cleaned), key=len, reverse=True)


def actual_files(source: Path) -> tuple[set[str], list[str]]:
    files: set[str] = set()
    errors: list[str] = []
    for root, dirs, names in os.walk(source, followlinks=False):
        root_path = Path(root)
        for name in list(dirs):
            candidate = root_path / name
            if is_reparse_point(candidate):
                errors.append(f"来源含符号链接目录：{candidate.relative_to(source)}")
                dirs.remove(name)
        for name in names:
            candidate = root_path / name
            rel = candidate.relative_to(source).as_posix()
            if is_reparse_point(candidate) or not candidate.is_file():
                errors.append(f"来源含非普通文件：{rel}")
                continue
            if rel != "manifest.json":
                files.add(rel)
    return files, errors


def verify_manifest(source: Path, manifest: dict) -> list[str]:
    errors: list[str] = []
    files = manifest.get("files")
    if not isinstance(files, list):
        return ["manifest 缺少 files 列表"]
    listed: set[str] = set()
    for item in files:
        if not isinstance(item, dict) or not isinstance(item.get("path"), str):
            errors.append("manifest 含无效文件条目")
            continue
        rel_name = item["path"]
        try:
            rel = safe_rel(rel_name)
        except ValueError as exc:
            errors.append(str(exc))
            continue
        if rel_name in listed:
            errors.append(f"manifest 路径重复：{rel_name}")
        listed.add(rel_name)
        path = source / rel
        if is_reparse_point(path) or not path.is_file():
            errors.append(f"缺失或非普通文件：{rel_name}")
            continue
        if not isinstance(item.get("size"), int) or isinstance(item.get("size"), bool) or item["size"] < 0:
            errors.append(f"大小字段无效：{rel_name}")
            continue
        if path.stat().st_size != item.get("size"):
            errors.append(f"大小不符：{rel_name}")
            continue
        digest = item.get("sha256")
        if not isinstance(digest, str) or not re.fullmatch(r"[0-9a-f]{64}", digest):
            errors.append(f"sha256 字段无效：{rel_name}")
            continue
        if sha256_file(path) != digest:
            errors.append(f"sha256 不符：{rel_name}")
        try:
            normalized_mode(item)
        except ValueError as exc:
            errors.append(str(exc))
    found, source_errors = actual_files(source)
    errors.extend(source_errors)
    for rel in sorted(found - listed):
        errors.append(f"manifest 未列出：{rel}")
    return errors


def reject_symlink_root(root: Path) -> None:
    if is_reparse_point(root):
        raise ValueError(f"拒绝符号链接目标根目录：{root}")


def safe_destination(root: Path, rel: Path) -> Path:
    reject_symlink_root(root)
    current = root
    for part in rel.parts:
        current = current / part
        if current.is_symlink() or is_reparse_point(current):
            raise ValueError(f"拒绝符号链接目标路径：{current}")
    return current


def copy_file(src: Path, dst: Path, *, force: bool, skipped: list[str], mode: int = 0o600) -> None:
    if dst.exists() and not force:
        skipped.append(f"已存在，未覆盖：{dst}")
        return
    if is_reparse_point(dst):
        raise ValueError(f"拒绝覆盖符号链接目标：{dst}")
    ensure_no_symlink_components(dst.parent)
    atomic_copy(src, dst, mode=mode)


def plan_copies(manifest: dict, workspace: Path, memory_dir: Path, environment_root: Path,
                skill_dir: Path) -> list[tuple[str, Path]]:
    plan: list[tuple[str, Path]] = []
    for item in manifest["files"]:
        rel_name = item["path"]
        rel = safe_rel(rel_name)
        if rel.parts[0] == "workspace":
            if len(rel.parts) < 2:
                raise ValueError(f"manifest 含无效工作区路径：{rel_name}")
            dst = safe_destination(workspace, Path(*rel.parts[1:]))
        elif rel.parts[0] == "memory":
            if len(rel.parts) < 2:
                raise ValueError(f"manifest 含无效记忆路径：{rel_name}")
            dst = safe_destination(memory_dir, Path(*rel.parts[1:]))
        elif rel.parts[0] == "environment":
            if len(rel.parts) < 2:
                raise ValueError(f"manifest 含无效环境路径：{rel_name}")
            dst = safe_destination(environment_root, Path(*rel.parts[1:]))
        elif rel.parts[0] == "skill-bundle" and len(rel.parts) > 1:
            dst = safe_destination(skill_dir, Path(*rel.parts[1:]))
        elif rel_name in TOP_LEVEL_DOCS:
            dst = safe_destination(workspace, Path("assistant/backup-info") / rel)
        elif rel_name == "restore.py":
            dst = safe_destination(workspace, Path("assistant/tools/restore.py"))
            plan.append((rel_name, safe_destination(workspace, Path("assistant/backup-info/restore.py"))))
        else:
            raise ValueError(f"manifest 含不支持的恢复路径：{rel_name}")
        plan.append((rel_name, dst))
    plan.append(("manifest.json", safe_destination(workspace, Path("assistant/backup-info/manifest.json"))))
    return plan


def rewrite_paths(value, old: str, new: str, counter: list[int]):
    if isinstance(value, str):
        count = value.count(old)
        if count:
            counter[0] += count
            return value.replace(old, new)
        return value
    if isinstance(value, list):
        return [rewrite_paths(item, old, new, counter) for item in value]
    if isinstance(value, dict):
        return {key: rewrite_paths(item, old, new, counter) for key, item in value.items()}
    return value


def preflight_plan(plan: list[tuple[str, Path]]) -> None:
    for _, dst in plan:
        ensure_no_symlink_components(dst.parent)
        if is_reparse_point(dst):
            raise ValueError(f"拒绝覆盖符号链接目标：{dst}")
        if dst.exists() and not is_plain_file(dst):
            raise ValueError(f"目标不是普通文件：{dst}")
        current = dst.parent
        while not current.exists() and current != current.parent:
            current = current.parent
        if not current.is_dir():
            raise ValueError(f"目标父路径不是目录：{current}")


def ensure_dir_tracked(path: Path, created: list[Path]) -> None:
    missing = []
    current = path
    while not current.exists() and current != current.parent:
        missing.append(current)
        current = current.parent
    if not current.is_dir():
        raise ValueError(f"目标父路径不是目录：{current}")
    for directory in reversed(missing):
        directory.mkdir()
        created.append(directory)


def copy_plan_transaction(plan: list[tuple[str, Path]], source: Path, workspace: Path,
                          force: bool, skipped: list[str], modes: dict[str, int]) -> None:
    """Copy all files with per-file rollback if any later copy fails."""
    created: list[Path] = []
    actions: list[tuple[Path, Path | None, int | None]] = []
    with tempfile.TemporaryDirectory(prefix="save-mode-restore-rollback-") as td:
        rollback_root = Path(td)
        try:
            for rel_name, dst in plan:
                ensure_dir_tracked(dst.parent, created)
                if dst.exists() and not force:
                    skipped.append(f"已存在，未覆盖：{dst}")
                    continue
                if is_reparse_point(dst) or (dst.exists() and not is_plain_file(dst)):
                    raise ValueError(f"目标不是普通文件：{dst}")
                mode = modes.get(rel_name, 0o600)
                old_backup = None
                old_mode = None
                if dst.exists():
                    old_mode = stat.S_IMODE(dst.stat().st_mode)
                    old_backup = rollback_root / f"{len(actions)}.bak"
                    atomic_copy(dst, old_backup, mode=old_mode)
                copy_file(source / safe_rel(rel_name), dst, force=force, skipped=skipped,
                          mode=mode)
                actions.append((dst, old_backup, old_mode))
        except BaseException:
            for dst, old_backup, old_mode in reversed(actions):
                try:
                    if old_backup is None:
                        unlink_plain_file(dst)
                    else:
                        atomic_copy(old_backup, dst, mode=old_mode or 0o600)
                except (OSError, ValueError):
                    pass
            for directory in reversed(created):
                try:
                    directory.rmdir()
                except OSError:
                    pass
            raise


def main() -> int:
    os.umask(0o077)
    for _stream in (sys.stdout, sys.stderr):
        if hasattr(_stream, "reconfigure"):
            _stream.reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, default=Path.cwd(), help="备份解压目录（默认当前目录）")
    parser.add_argument("--workspace", type=Path, required=True, help="新工作区目录")
    parser.add_argument("--memory-dir", type=Path, help="记忆目录（默认 <workspace>/memory）")
    parser.add_argument("--skill-dir", type=Path, help="随包技能副本恢复位置（默认 <workspace>/save-mode-skill）")
    parser.add_argument("--home", type=Path, help="目标 home；仅在 --merge-environment 时使用")
    parser.add_argument("--merge-environment", action="store_true", help="把 environment/ 写回目标 home")
    parser.add_argument("--force", action="store_true", help="允许覆盖已存在文件")
    parser.add_argument("--dry-run", action="store_true", help="只校验和预览，不写文件")
    args = parser.parse_args()

    raw_source = args.source.expanduser()
    if raw_source.is_symlink():
        print(f"拒绝符号链接来源目录：{raw_source}", file=sys.stderr)
        return 1
    source = raw_source.resolve()
    raw_workspace = args.workspace.expanduser()
    reject_symlink_root(raw_workspace)
    workspace = raw_workspace.resolve()
    raw_memory = args.memory_dir.expanduser() if args.memory_dir else workspace / "memory"
    reject_symlink_root(raw_memory)
    memory_dir = raw_memory.resolve()
    raw_skill_dir = args.skill_dir.expanduser() if args.skill_dir else workspace / "save-mode-skill"
    reject_symlink_root(raw_skill_dir)
    skill_dir = raw_skill_dir.resolve()
    if args.merge_environment:
        if not args.home:
            print("--merge-environment 需要同时指定 --home", file=sys.stderr)
            return 1
        raw_environment = args.home.expanduser()
        reject_symlink_root(raw_environment)
        environment_root = raw_environment.resolve()
        environment_mode = f"合并到 {environment_root}"
    else:
        environment_root = workspace / "restored-environment"
        environment_mode = f"暂存到 {environment_root}"

    manifest_path = source / "manifest.json"
    if not manifest_path.is_file():
        print(f"找不到 manifest.json：{manifest_path}", file=sys.stderr)
        return 1
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        print(f"manifest 读取失败：{exc}", file=sys.stderr)
        return 1
    if manifest.get("format") != "ccc-save-mode-full-backup-v1":
        print(f"不支持的备份格式：{manifest.get('format')}", file=sys.stderr)
        return 1

    errors = verify_manifest(source, manifest)
    if errors:
        print("备份校验失败：", file=sys.stderr)
        for error in errors[:50]:
            print(f"  - {error}", file=sys.stderr)
        if len(errors) > 50:
            print(f"  ... 另有 {len(errors) - 50} 项", file=sys.stderr)
        return 1

    if workspace.exists() and not workspace.is_dir():
        print(f"目标工作区不是目录：{workspace}", file=sys.stderr)
        return 1
    if workspace.is_dir() and any(workspace.iterdir()) and not args.force:
        print(f"目标工作区非空且未指定 --force：{workspace}", file=sys.stderr)
        return 1

    try:
        plan = plan_copies(manifest, workspace, memory_dir, environment_root, skill_dir)
    except ValueError as exc:
        print(f"恢复目标校验失败：{exc}", file=sys.stderr)
        return 1

    skipped: list[str] = []
    replacements = [0]
    try:
        old_workspaces = workspace_aliases(manifest)
        modes = {item["path"]: normalized_mode(item) for item in manifest["files"]}
        modes["manifest.json"] = 0o600
        preflight_plan(plan)
    except ValueError as exc:
        print(f"恢复目标校验失败：{exc}", file=sys.stderr)
        return 1

    if args.dry_run:
        print(f"校验通过：{len(manifest.get('files', []))} 个文件")
        print(f"来源：{source}")
        print(f"目标工作区：{workspace}")
        print(f"记忆目录：{memory_dir}")
        print(f"技能副本目录：{skill_dir}")
        print(f"环境模式：{environment_mode}")
        return 0

    copy_plan_transaction(plan, source, workspace, args.force, skipped, modes)

    for rel in (".claude/settings.local.json", ".claude/settings.json"):
        settings = safe_destination(workspace, Path(rel))
        if settings.is_file() and old_workspaces:
            try:
                data = json.loads(settings.read_text(encoding="utf-8"))
                for old_workspace in old_workspaces:
                    data = rewrite_paths(data, old_workspace, str(workspace), replacements)
                atomic_write(settings, (json.dumps(data, ensure_ascii=False, indent=2) + "\n").encode("utf-8"), mode=0o600)
            except (OSError, ValueError) as exc:
                skipped.append(f"设置路径改写失败：{exc}")

    backup_info = safe_destination(workspace, Path("assistant/backup-info"))
    backup_info.mkdir(parents=True, exist_ok=True)
    report_path = backup_info / "RESTORE-REPORT.md"
    report = f"""# 存档模式恢复报告

- 时间：{dt.datetime.now().astimezone().isoformat(timespec='seconds')}
- 来源：`{source}`
- 目标工作区：`{workspace}`
- 记忆目录：`{memory_dir}`
- 技能副本目录：`{skill_dir}`
- 环境模式：{environment_mode}
- manifest 校验：通过（{len(manifest.get('files', []))} 个文件）
- 设置路径替换：{replacements[0]} 处
- 跳过/未覆盖：{len(skipped)} 项

## 跳过项

""" + ("\n".join(f"- {item}" for item in skipped) if skipped else "- 无") + "\n"
    atomic_write(report_path, report.encode("utf-8"), mode=0o600)

    print(f"校验通过：{len(manifest.get('files', []))} 个文件")
    print(f"工作区：{workspace}")
    print(f"记忆：{memory_dir}")
    print(f"技能副本：{skill_dir}")
    print(f"环境：{environment_mode}")
    print(f"路径替换：{replacements[0]} 处")
    print(f"恢复报告：{report_path}")
    if skipped:
        print(f"跳过/未覆盖：{len(skipped)} 项（详见恢复报告）")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (OSError, ValueError, shutil.Error) as exc:
        print(f"恢复失败：{exc}", file=sys.stderr)
        raise SystemExit(1)
