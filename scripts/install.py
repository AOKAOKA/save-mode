#!/usr/bin/env python3
"""安装 Save Mode 技能并生成 INSTALL-MANIFEST.json。"""

from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import os
import shutil
import sys
import tarfile
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from save_mode_stdio import ensure_utf8_stdio
ensure_utf8_stdio()
from save_mode_install_lock import install_lock
from save_mode_fs import atomic_write, is_plain_file, is_reparse_point, reject_symlink_tree

SKIP_DIRS = {".git", "__pycache__", ".pytest_cache"}
WORKSPACE_FILES = ("CLAUDE.md", "AGENTS.md", "START-HERE.md")


def file_hash(path: Path) -> str | None:
    return sha256(path) if path.is_file() and not path.is_symlink() else None


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def backup_workspace(workspace: Path, backup_root: Path, stamp: str) -> Path:
    backup_root.mkdir(parents=True, exist_ok=True, mode=0o700)
    backup = backup_root / f"pre-skill-{stamp}.tar.gz"
    with tarfile.open(backup, "w:gz") as tar:
        for rel in WORKSPACE_FILES:
            path = workspace / rel
            if is_plain_file(path):
                tar.add(path, arcname=rel)
    os.chmod(backup, 0o600)
    return backup


def restore_workspace(workspace: Path, backup: Path, before: dict[str, str | None]) -> None:
    with tempfile.TemporaryDirectory(prefix="save-mode-workspace-rollback-") as td:
        root = Path(td).resolve()
        with tarfile.open(backup, "r:gz") as tar:
            for member in tar.getmembers():
                destination = (root / member.name).resolve()
                if not destination.is_relative_to(root):
                    raise ValueError(f"工作区备份路径越界：{member.name}")
                if member.issym() or member.islnk() or not member.isfile():
                    raise ValueError(f"工作区备份含非普通文件：{member.name}")
            tar.extractall(root)
        for rel in WORKSPACE_FILES:
            path = workspace / rel
            if before[rel] is None:
                path.unlink(missing_ok=True)
            else:
                source = root / rel
                if not source.is_file() or source.is_symlink():
                    raise RuntimeError(f"工作区回滚备份缺失或非法：{rel}")
                atomic_write(path, source.read_bytes(), mode=0o600)


def main() -> int:
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--target", type=Path, default=Path.home() / ".claude" / "skills" / "save-mode")
    parser.add_argument("--workspace", type=Path, help="应用模板时的工作区")
    parser.add_argument("--apply-workspace", action="store_true", help="备份并应用 CLAUDE.md/AGENTS.md/START-HERE.md 模板")
    parser.add_argument("--force", action="store_true")
    args = parser.parse_args()
    raw_source = args.source.expanduser()
    if raw_source.is_symlink():
        print(f"拒绝符号链接来源：{raw_source}", file=sys.stderr)
        return 1
    source = raw_source.resolve()
    try:
        reject_symlink_tree(source, SKIP_DIRS)
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 1
    raw_target = args.target.expanduser()
    if is_reparse_point(raw_target):
        print(f"拒绝写入符号链接目标：{raw_target}", file=sys.stderr)
        return 1
    target = raw_target.resolve()
    if target.name != "save-mode":
        print(f"安装目标目录名必须是 save-mode：{target}", file=sys.stderr)
        return 1
    current_workspace = args.workspace.expanduser().resolve() if args.workspace else Path.cwd().resolve()
    if current_workspace == target or current_workspace.is_relative_to(target):
        print(f"安装目标不能包含当前工作区：target={target} workspace={current_workspace}", file=sys.stderr)
        return 1
    if source == target or target.is_relative_to(source) or source.is_relative_to(target):
        print(f"来源与目标不能互相包含：source={source} target={target}", file=sys.stderr)
        return 1
    if args.apply_workspace and not args.workspace:
        print("--apply-workspace 需要同时指定 --workspace", file=sys.stderr)
        return 1
    if not (source / "SKILL.md").is_file():
        print(f"来源不像技能仓库：{source}", file=sys.stderr)
        return 1

    workspace = None
    before: dict[str, str | None] = {}
    if args.apply_workspace:
        raw_workspace = args.workspace.expanduser()
        if raw_workspace.is_symlink() or not raw_workspace.is_dir():
            print(f"工作区不存在或为符号链接：{raw_workspace}", file=sys.stderr)
            return 1
        workspace = raw_workspace.resolve()
        if workspace == target or workspace.is_relative_to(target):
            print(f"安装目标不能包含工作区：target={target} workspace={workspace}", file=sys.stderr)
            return 1
        for rel in WORKSPACE_FILES:
            path = workspace / rel
            if path.is_symlink():
                print(f"拒绝覆盖符号链接工作区文件：{path}", file=sys.stderr)
                return 1
            if not (source / "templates" / rel).is_file():
                print(f"技能缺少工作区模板：{source / 'templates' / rel}", file=sys.stderr)
                return 1
            before[rel] = file_hash(path)

    target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    with install_lock(target.parent / "save-mode-install.lock"):
        if target.exists() and not target.is_dir():
            print(f"目标不是目录：{target}", file=sys.stderr)
            return 1
        if target.exists() and not args.force:
            print(f"目标已存在；如需覆盖请用 --force：{target}", file=sys.stderr)
            return 1
        if target.exists() and any(target.iterdir()):
            is_skill = (target / "SKILL.md").is_file() or (target / "INSTALL-MANIFEST.json").is_file()
            if not is_skill:
                print(f"目标非空且不是已安装技能，拒绝覆盖：{target}", file=sys.stderr)
                return 1

        stamp = dt.datetime.now().strftime("%Y%m%d-%H%M%S-%f")
        backup_root = target.parent / "save-mode-install-backups"
        backup_root.mkdir(parents=True, exist_ok=True, mode=0o700)
        old_backup = None
        if target.exists():
            old_backup = backup_root / f"save-mode-skill-{stamp}.tar.gz"
            with tarfile.open(old_backup, "w:gz") as tar:
                tar.add(target, arcname="save-mode")
            os.chmod(old_backup, 0o600)

        workspace_backup = None
        if workspace:
            workspace_backup = backup_workspace(workspace, workspace / "backups" / "skill-migration", stamp)

        stage = Path(tempfile.mkdtemp(prefix=".save-mode-install-", dir=target.parent))
        holding = backup_root / f".save-mode-old-{stamp}"
        committed = False
        try:
            shutil.copytree(source, stage, dirs_exist_ok=True, symlinks=True,
                            ignore=shutil.ignore_patterns(*SKIP_DIRS, "*.pyc", "*.pyo", "INSTALL-MANIFEST.json"))
            # copytree(symlinks=True) preserves links instead of following them; reject
            # any link that appeared between the preflight and the copy.
            reject_symlink_tree(stage, SKIP_DIRS)
            workspace_migration = None
            if workspace:
                after = {rel: file_hash(stage / "templates" / rel) for rel in WORKSPACE_FILES}
                if any(value is None for value in after.values()):
                    raise ValueError("工作区模板不是普通文件")
                workspace_migration = {
                    "workspace": str(workspace),
                    "backup": str(workspace_backup),
                    "files": {rel: {"before": before[rel], "after": after[rel]} for rel in WORKSPACE_FILES},
                }
            files = []
            for path in sorted(stage.rglob("*")):
                if path.is_file() and path.name != "INSTALL-MANIFEST.json":
                    files.append({"path": path.relative_to(stage).as_posix(),
                                  "size": path.stat().st_size, "sha256": sha256(path)})
            manifest = {
                "format": "save-mode-skill-install-v1",
                "installed_at": dt.datetime.now().astimezone().isoformat(timespec="seconds"),
                "source": str(source),
                "target": str(target),
                "files": files,
                "workspace_migration": workspace_migration,
            }
            (stage / "INSTALL-MANIFEST.json").write_text(
                json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            os.chmod(stage / "INSTALL-MANIFEST.json", 0o600)

            if target.exists():
                target.replace(holding)
            try:
                stage.replace(target)
                committed = True
            except BaseException:
                if holding.exists():
                    holding.replace(target)
                raise

            if workspace:
                try:
                    for rel in WORKSPACE_FILES:
                        template = target / "templates" / rel
                        if not template.is_file() or template.is_symlink():
                            raise ValueError(f"工作区模板不是普通文件：{rel}")
                        atomic_write(workspace / rel, template.read_bytes(), mode=0o600)
                except BaseException:
                    committed = False
                    try:
                        restore_workspace(workspace, workspace_backup, before)
                    finally:
                        shutil.rmtree(target, ignore_errors=True)
                        if holding.exists():
                            holding.replace(target)
                    raise
            if holding.exists():
                shutil.rmtree(holding)
        finally:
            if stage.exists():
                shutil.rmtree(stage, ignore_errors=True)
            if not committed and holding.exists() and not target.exists():
                holding.replace(target)

        receipt = {"result": "installed", "target": str(target), "files": len(files)}
        if old_backup:
            receipt["previous_backup"] = str(old_backup)
            print(f"已备份旧技能：{old_backup}")
        if workspace_migration:
            receipt["workspace_migration"] = workspace_migration
        print(json.dumps(receipt, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
