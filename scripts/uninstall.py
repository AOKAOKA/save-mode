#!/usr/bin/env python3
"""安全卸载 Save Mode 技能：默认 dry-run，--yes 才删除，删除前备份。"""

from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import os
import shutil
import stat
import sys
import tarfile
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from save_mode_stdio import ensure_utf8_stdio
ensure_utf8_stdio()
from save_mode_install_lock import install_lock
from save_mode_fs import atomic_write, is_plain_file, is_reparse_point

MANIFEST = "INSTALL-MANIFEST.json"
PROTECTED = (
    "CLAUDE.md", "AGENTS.md", "assistant/HANDOFF.md", "assistant/SAVE-MODE.md",
    "memory/MEMORY.md", ".claude/settings.local.json",
)


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def snapshot(workspace: Path) -> dict[str, str]:
    result = {}
    for rel in PROTECTED:
        path = workspace / rel
        if path.is_file() and not path.is_symlink():
            result[rel] = sha256(path)
    return result


def file_hash(path: Path) -> str | None:
    return sha256(path) if path.is_file() and not path.is_symlink() else None


def prepare_workspace_restore(workspace: Path, migration, extract_root: Path,
                              force_restore: bool) -> tuple[list[dict], list[str]]:
    actions: list[dict] = []
    kept: list[str] = []
    if not migration or not migration.get("workspace"):
        return actions, kept
    if Path(str(migration["workspace"])).resolve() != workspace:
        return actions, kept
    backup_path = Path(str(migration.get("backup") or ""))
    records = migration.get("files", {})
    if not backup_path.is_file() or not isinstance(records, dict):
        raise ValueError(f"工作区迁移备份缺失或清单无效：{backup_path}")
    with tarfile.open(backup_path, "r:gz") as tar:
        members = tar.getmembers()
        for member in members:
            destination = (extract_root / member.name).resolve()
            if not destination.is_relative_to(extract_root):
                raise ValueError(f"工作区备份路径越界：{member.name}")
            if member.issym() or member.islnk() or not member.isfile():
                raise ValueError(f"工作区备份含非普通文件：{member.name}")
        tar.extractall(extract_root)
    for rel, hashes in records.items():
        rel_path = Path(rel)
        if rel_path.is_absolute() or ".." in rel_path.parts or not isinstance(hashes, dict):
            raise ValueError(f"工作区迁移记录无效：{rel}")
        path = workspace / rel
        if path.is_symlink():
            raise ValueError(f"拒绝恢复符号链接工作区文件：{path}")
        current = file_hash(path)
        before_hash = hashes.get("before")
        after_hash = hashes.get("after")
        if current == before_hash:
            continue
        if current != after_hash and not force_restore:
            kept.append(str(path))
            continue
        source = extract_root / rel
        if before_hash is not None and not source.is_file():
            raise ValueError(f"工作区恢复源缺失：{rel}")
        actions.append({
            "rel": rel, "path": path, "source": source if before_hash is not None else None,
            "before": before_hash,
            "current_bytes": path.read_bytes() if path.is_file() else None,
            "current_mode": stat.S_IMODE(path.stat().st_mode) if path.is_file() else None,
        })
    return actions, kept


def apply_workspace_actions(actions: list[dict]) -> list[str]:
    restored: list[str] = []
    for action in actions:
        path: Path = action["path"]
        if action["source"] is None:
            path.unlink(missing_ok=True)
        else:
            path.parent.mkdir(parents=True, exist_ok=True)
            if path.is_symlink():
                raise ValueError(f"拒绝恢复符号链接工作区文件：{path}")
            atomic_write(path, action["source"].read_bytes(), mode=action.get("mode", 0o600))
        if file_hash(path) != action["before"]:
            raise RuntimeError(f"工作区设置恢复校验失败：{path}")
        restored.append(str(path))
    return restored


def rollback_workspace_actions(actions: list[dict]) -> None:
    for action in reversed(actions):
        path: Path = action["path"]
        data = action["current_bytes"]
        if data is None:
            path.unlink(missing_ok=True)
        else:
            path.parent.mkdir(parents=True, exist_ok=True)
            if path.is_symlink():
                raise ValueError(f"拒绝回滚到符号链接工作区文件：{path}")
            atomic_write(path, data, mode=action["current_mode"])


def main() -> int:
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--target", type=Path, default=Path.home() / ".claude" / "skills" / "save-mode")
    parser.add_argument("--workspace", type=Path, help="用于核对工作区文件未被卸载改动")
    parser.add_argument("--remove-workspace-hooks", action="store_true", help="只删除与技能清单哈希完全一致的工作区钩子")
    parser.add_argument("--backup-dir", type=Path)
    parser.add_argument("--force", action="store_true", help="允许清单缺失、文件被修改或目录名不是 save-mode")
    parser.add_argument("--force-restore-workspace", action="store_true", help="即使安装后工作区文件被修改，也恢复安装前备份")
    parser.add_argument("--yes", action="store_true", help="确认实际删除；不带此参数只做 dry-run")
    args = parser.parse_args()
    raw_target = args.target.expanduser()
    if is_reparse_point(raw_target):
        print(f"拒绝删除符号链接目标：{raw_target}", file=sys.stderr)
        return 1
    target = raw_target.resolve()
    workspace = args.workspace.resolve() if args.workspace else None
    target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    with install_lock(target.parent / "save-mode-install.lock"):
        if not target.exists():
            print(f"技能目录不存在：{target}")
            return 0
        if not target.is_dir() or is_reparse_point(target):
            print(f"目标不是普通目录：{target}", file=sys.stderr)
            return 1
        if target.name != "save-mode" and not args.force:
            print(f"拒绝删除非 save-mode 目录：{target}；如确需删除请用 --force", file=sys.stderr)
            return 1

        manifest_path = target / MANIFEST
        manifest = None
        if manifest_path.is_file():
            try:
                manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            except (OSError, ValueError) as exc:
                print(f"安装清单损坏：{exc}", file=sys.stderr)
        if not isinstance(manifest, dict) or manifest.get("format") != "save-mode-skill-install-v1":
            if not args.force:
                print("缺少有效 INSTALL-MANIFEST.json；实际卸载已被拒绝。可用 --force 强制备份后删除。", file=sys.stderr)
                return 0 if not args.yes else 1
            manifest = {"files": []}

        listed = {}
        for item in manifest.get("files", []):
            if not isinstance(item, dict) or not isinstance(item.get("path"), str):
                continue
            rel = Path(item["path"])
            if rel.is_absolute() or ".." in rel.parts:
                print(f"安装清单路径越界，拒绝卸载：{item['path']}", file=sys.stderr)
                return 1
            listed[item["path"]] = item
        missing, modified = [], []
        for rel, item in listed.items():
            path = target / rel
            if not path.is_file() or path.is_symlink():
                missing.append(rel)
            elif sha256(path) != item.get("sha256"):
                modified.append(rel)
        actual = {
            p.relative_to(target).as_posix()
            for p in target.rglob("*")
            if p.is_file() and not p.is_symlink()
            and "__pycache__" not in p.relative_to(target).parts
            and p.suffix not in {".pyc", ".pyo"}
        }
        extra = sorted(actual - set(listed) - {MANIFEST})
        before = snapshot(workspace) if workspace else {}

        print(f"目标：{target}")
        print(f"清单文件：{len(listed)}；缺失：{len(missing)}；修改：{len(modified)}；额外：{len(extra)}")
        for rel in missing[:20]: print(f"  MISSING {rel}")
        for rel in modified[:20]: print(f"  MODIFIED {rel}")
        for rel in extra[:20]: print(f"  EXTRA {rel}")
        if workspace:
            print(f"工作区保护文件：{len(before)} 个")
        if args.remove_workspace_hooks:
            print("工作区钩子：只清理哈希完全匹配的文件")
        if not args.yes:
            print("dry-run：未删除任何文件。确认后加 --yes。")
            return 0
        if (missing or modified or extra) and not args.force:
            print("技能目录与安装清单不一致；拒绝删除。请先检查，或用 --force 强制备份后删除。", file=sys.stderr)
            return 1

        backup_root = (args.backup_dir.resolve() if args.backup_dir else
                       (workspace / "backups" / "skill-uninstall" if workspace else target.parent / "save-mode-uninstall-backups"))
        if backup_root.is_relative_to(target):
            print(f"备份目录不能位于技能目录内：{backup_root}", file=sys.stderr)
            return 1
        backup_root.mkdir(parents=True, exist_ok=True, mode=0o700)
        stamp = dt.datetime.now().strftime("%Y%m%d-%H%M%S-%f")
        backup = backup_root / f"save-mode-skill-{stamp}.tar.gz"
        with tarfile.open(backup, "w:gz") as tar:
            tar.add(target, arcname="save-mode")
        os.chmod(backup, 0o600)

        migration = manifest.get("workspace_migration")
        actions: list[dict] = []
        kept_workspace: list[str] = []
        with tempfile.TemporaryDirectory(prefix="save-mode-workspace-restore-") as td:
            extract_root = Path(td).resolve()
            try:
                if workspace and migration and migration.get("workspace"):
                    actions, kept_workspace = prepare_workspace_restore(
                        workspace, migration, extract_root, args.force_restore_workspace)
            except (OSError, ValueError, RuntimeError, tarfile.TarError) as exc:
                print(f"工作区恢复预检失败，未删除技能：{exc}", file=sys.stderr)
                return 1

            removed_hooks, kept_hooks = [], []
            hook_actions: list[dict] = []
            if args.remove_workspace_hooks and workspace:
                hooks = workspace / "hooks"
                if is_reparse_point(hooks):
                    print(f"拒绝操作符号链接 hooks 目录：{hooks}", file=sys.stderr)
                    return 1
                if hooks.exists() and not hooks.is_dir():
                    print(f"hooks 不是目录：{hooks}", file=sys.stderr)
                    return 1
                for rel, item in listed.items():
                    if not rel.startswith("scripts/") or not rel.endswith(".py"):
                        continue
                    path = hooks / Path(rel).name
                    if not is_plain_file(path):
                        continue
                    if sha256(path) == item.get("sha256"):
                        hook_actions.append({
                            "path": path,
                            "bytes": path.read_bytes(),
                            "mode": stat.S_IMODE(path.stat().st_mode),
                        })
                    else:
                        kept_hooks.append(str(path))

            holding = target.parent / f".save-mode-uninstall-{stamp}"
            target.replace(holding)
            try:
                restored_workspace = apply_workspace_actions(actions)
                for action in hook_actions:
                    action["path"].unlink()
                    removed_hooks.append(str(action["path"]))
                hooks = workspace / "hooks" if workspace else None
                if hooks and hooks.is_dir() and not any(hooks.iterdir()):
                    hooks.rmdir()
            except BaseException as exc:
                for action in reversed(hook_actions):
                    path = action["path"]
                    path.parent.mkdir(parents=True, exist_ok=True)
                    path.write_bytes(action["bytes"])
                    os.chmod(path, action["mode"])
                rollback_workspace_actions(actions)
                holding.replace(target)
                print(f"工作区或钩子恢复失败，已回滚卸载：{exc}", file=sys.stderr)
                return 1
            shutil.rmtree(holding)

        after = snapshot(workspace) if workspace else {}
        if not restored_workspace and before != after:
            print("警告：卸载前后工作区保护文件哈希发生变化。", file=sys.stderr)
            return 1
        receipt = {
            "result": "uninstalled",
            "target": str(target),
            "backup": str(backup),
            "removed_hooks": removed_hooks,
            "kept_hooks": kept_hooks,
            "restored_workspace_files": restored_workspace,
            "kept_workspace_files": kept_workspace,
            "workspace_protected_files": len(before),
        }
        print(json.dumps(receipt, ensure_ascii=False, indent=2))
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
