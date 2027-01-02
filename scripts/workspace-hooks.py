#!/usr/bin/env python3
"""旧存档模式工作区钩子一键升级 / 回滚工具（默认 dry-run，--yes 才写入）。

只管理工作区 hooks/ 下的运行时脚本和存档模式钩子注册：
- 不碰自定义脚本（如 priv-guard.py、custom.py）和非运行时文件；
- 不动 CLAUDE.md、HANDOFF、记忆和 assistant/ 数据（除清单本身）；
- 自动合并 settings，去掉旧版 handoff-inject / 重复注册并改写旧路径；
- 升级与回滚都先打 tar.gz 备份，回滚能把旧脚本与旧 settings 原样恢复。
"""

from __future__ import annotations

import argparse
import ast
import copy
import datetime as dt
import hashlib
import io
import json
import os
import re
import shlex
import stat
import sys
import tarfile
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.dont_write_bytecode = True
sys.path.insert(0, str(HERE))
from save_mode_stdio import ensure_utf8_stdio
ensure_utf8_stdio()
from save_mode_install_lock import install_lock
from save_mode_fs import (atomic_copy, atomic_write, ensure_no_symlink_components,
                          is_plain_file, is_reparse_point, path_within, safe_rel,
                          unlink_plain_file)

HOOK_ENTRIES = (
    "session-start-pointer.py", "protocol-check.py", "handoff-store.py",
    "session-end-capture.py", "save-mode-checkpoint.py",
    "session-start-context.py", "session-ack.py", "save-mode-maintenance.py",
    "handoff-inject.py", "handoff-archive.py", "handoff-prune.py",
    "session-index.py", "session-search.py",
    "memory-find.py", "memory-lint.py", "memory-index-sync.py",
    "memory-index-trim.py",
)
# 出现在旧存档模式 settings 里的脚本名；升级时只替换这些脚本对应的注册项。
KNOWN_HOOK_SCRIPTS = {
    "session-start-pointer.py", "handoff-inject.py", "session-start-context.py",
    "protocol-check.py", "handoff-store.py", "session-ack.py",
    "session-end-capture.py", "memory-index-sync.py",
}
LEGACY_SESSION_START = {"handoff-inject.py", "session-start-context.py", "memory-index-sync.py"}
FORMAT = "save-mode-workspace-hooks-v1"
TRANSACTION_FORMAT = "save-mode-workspace-hooks-transaction-v1"
WINDOWS_ABS = re.compile(r"^[A-Za-z]:[\\/]")


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def file_hash(path: Path) -> str | None:
    return sha256(path) if path.is_file() and not path.is_symlink() else None


def runtime_files(script_dir: Path) -> list[str]:
    """返回用户向运行时脚本 + 本地 import 闭包，不带安装/卸载/备份工具。"""
    by_stem = {p.stem: p.name for p in script_dir.glob("*.py")}
    by_name = set(by_stem.values())
    seen: set[str] = set()

    def visit(name: str) -> None:
        if name in seen:
            return
        if name not in by_name:
            raise ValueError(f"缺少运行时脚本：{name}")
        seen.add(name)
        tree = ast.parse((script_dir / name).read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    if alias.name in by_stem:
                        visit(by_stem[alias.name])
            elif isinstance(node, ast.ImportFrom) and node.module in by_stem:
                visit(by_stem[node.module])

    for entry in HOOK_ENTRIES:
        visit(entry)
    return sorted(seen)


def command_script(command) -> str | None:
    """Return the script argument of an interpreter command, never a stray .py option."""
    if not isinstance(command, str) or not command:
        return None
    try:
        parts = shlex.split(command, posix=(os.name != "nt"))
    except ValueError:
        parts = command.split()
    for index, part in enumerate(parts):
        clean = part.strip('"').strip("'").replace("\\", "/")
        base = clean.rsplit("/", 1)[-1].lower()
        is_python = base == "py" or bool(re.fullmatch(r"python(?:\d+(?:\.\d+)*)?(?:\.exe)?", base))
        if not is_python:
            continue
        rest = parts[index + 1:]
        if any(item in {"-m", "--module", "-c", "--command"} for item in rest):
            return None
        for item in rest:
            candidate = item.strip('"').strip("'").replace("\\", "/")
            if candidate.startswith("-"):
                continue
            if candidate.endswith(".py"):
                return candidate.rsplit("/", 1)[-1]
        return None
    return None


def is_stale_path(command, workspace: Path) -> bool:
    if not isinstance(command, str):
        return False
    for token in command.split():
        token = token.strip('"').strip("'")
        if not token.endswith(".py"):
            continue
        if token.startswith("/") or WINDOWS_ABS.match(token):
            try:
                return Path(token).resolve().parent != (workspace / "hooks").resolve()
            except OSError:
                return True
    return False


def read_json(path: Path) -> dict:
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError(f"配置不是 JSON 对象：{path}")
    hooks = data.get("hooks")
    if hooks is not None and not isinstance(hooks, dict):
        raise ValueError(f"hooks 字段不是对象：{path}")
    return data


def canonical_hooks(script_dir: Path, existing: list[dict], with_preview: bool) -> dict:
    template = json.loads((script_dir / "settings.example.json").read_text(encoding="utf-8"))["hooks"]
    result = copy.deepcopy(template)
    has_preview = with_preview or any("session-end-capture.py" in json.dumps(d.get("hooks", {})) for d in existing)
    if has_preview:
        result["SessionEnd"] = [{
            "hooks": [{
                "type": "command",
                "command": 'python3 -I "$CLAUDE_PROJECT_DIR/hooks/session-end-capture.py"',
                "timeout": 10,
            }],
        }]
    return result


def merge_hooks(settings: dict, canonical: dict) -> tuple[dict, list[str], list[str]]:
    """替换 Save Mode 钩子项为 canonical 版本，保留其余用户钩子与 settings 字段。"""
    if not isinstance(settings, dict):
        raise ValueError("settings 必须是对象")
    new = copy.deepcopy(settings)
    old_hooks = new.get("hooks") or {}
    if not isinstance(old_hooks, dict):
        raise ValueError("hooks 必须是对象")
    merged: dict[str, list] = {}
    removed: list[str] = []
    preserved: list[str] = []
    for event, groups in old_hooks.items():
        if not isinstance(groups, list):
            raise ValueError(f"hooks.{event} 不是列表")
        kept_groups = []
        for group in groups:
            if not isinstance(group, dict):
                raise ValueError(f"hooks.{event} 含非对象分组")
            hooks_list = group.get("hooks") or []
            if not isinstance(hooks_list, list):
                raise ValueError(f"hooks.{event}.hooks 不是列表")
            kept_hooks = []
            for item in hooks_list:
                if not isinstance(item, dict):
                    raise ValueError(f"hooks.{event} 含非对象钩子")
                script = command_script(item.get("command"))
                legacy_index = script == "memory-index-sync.py" and event != "SessionStart"
                if script in KNOWN_HOOK_SCRIPTS and not legacy_index:
                    removed.append(script)
                else:
                    kept_hooks.append(item)
                    preserved.append(script or "custom")
            if kept_hooks:
                new_group = dict(group)
                new_group["hooks"] = kept_hooks
                kept_groups.append(new_group)
        if kept_groups:
            merged[event] = kept_groups
    for event, groups in canonical.items():
        merged.setdefault(event, []).extend(copy.deepcopy(groups))
    new["hooks"] = merged
    return new, removed, sorted(set(preserved))


def settings_targets(workspace: Path, explicit: Path | None) -> list[Path]:
    if explicit:
        raw = explicit.expanduser()
        if raw.is_absolute():
            return [raw.resolve()]
        return [(workspace / raw).resolve()]
    candidates = [workspace / ".claude" / "settings.local.json", workspace / ".claude" / "settings.json"]
    found = [p.resolve() for p in candidates if p.is_file()]
    return found or [(workspace / ".claude" / "settings.local.json").resolve()]


def manifest_path(workspace: Path) -> Path:
    return workspace / "assistant" / ".hooks" / "workspace-hooks.json"


def transaction_path(workspace: Path) -> Path:
    return workspace / "assistant" / ".hooks" / "workspace-hooks-transaction.json"


def validate_hooks_dir(workspace: Path) -> Path:
    hooks = workspace / "hooks"
    if is_reparse_point(hooks):
        raise ValueError(f"拒绝符号链接 hooks 目录：{hooks}")
    if hooks.exists() and not hooks.is_dir():
        raise ValueError(f"hooks 不是目录：{hooks}")
    return hooks


def validate_state_dir(workspace: Path) -> None:
    state = workspace / "assistant" / ".hooks"
    ensure_no_symlink_components(state, root=workspace)


def validate_backup_parent(workspace: Path, path: Path) -> None:
    ensure_no_symlink_components(path.parent, root=workspace)


def managed_name(value: str) -> str:
    if not isinstance(value, str) or not value or value in {".", ".."}:
        raise ValueError(f"无效受管文件名：{value!r}")
    if "/" in value or "\\" in value or WINDOWS_ABS.match(value):
        raise ValueError(f"受管文件名不能含路径：{value}")
    return value


def settings_hash(data: dict) -> str:
    return hashlib.sha256((json.dumps(data, ensure_ascii=False, indent=2) + "\n").encode("utf-8")).hexdigest()


def validate_rollback_manifest(workspace: Path, manifest: dict) -> Path:
    if not isinstance(manifest, dict) or manifest.get("format") not in {FORMAT, TRANSACTION_FORMAT}:
        raise ValueError("清单格式不受支持")
    files = manifest.get("files")
    if not isinstance(files, dict):
        raise ValueError("清单 files 必须是对象")
    for name, hashes in files.items():
        managed_name(name)
        if not isinstance(hashes, dict):
            raise ValueError(f"清单文件记录无效：{name}")
    backup = Path(str(manifest.get("backup") or ""))
    backup_root = (workspace / "backups" / "workspace-hooks").resolve()
    if not backup.is_file() or not path_within(backup.resolve(), backup_root):
        raise ValueError(f"升级前备份缺失或不在受信目录：{backup}")
    for key in ("settings_before", "settings_after"):
        values = manifest.get(key) or {}
        if not isinstance(values, dict):
            raise ValueError(f"清单 {key} 必须是对象")
        for raw_path in values:
            path = Path(raw_path)
            if not path.is_absolute() or not path_within(path.resolve(), workspace.resolve()):
                raise ValueError(f"清单设置路径越界：{raw_path}")
    return backup


def load_rollback_manifest(workspace: Path) -> tuple[dict, Path]:
    validate_state_dir(workspace)
    final = manifest_path(workspace)
    transaction = transaction_path(workspace)
    source = final if final.is_file() else transaction
    if not source.is_file():
        raise ValueError(f"没有升级清单：{final}")
    manifest = json.loads(source.read_text(encoding="utf-8"))
    validate_rollback_manifest(workspace, manifest)
    return manifest, source


def write_bytes(path: Path, data: bytes, mode: int | None = None) -> None:
    atomic_write(path, data, mode=mode if mode is not None else 0o600)


def write_settings(path: Path, data: dict) -> None:
    if is_reparse_point(path):
        raise ValueError(f"拒绝写入符号链接配置：{path}")
    mode = stat.S_IMODE(path.lstat().st_mode) if path.exists() else 0o600
    if mode & 0o077:
        mode &= 0o700
    write_bytes(path, (json.dumps(data, ensure_ascii=False, indent=2) + "\n").encode("utf-8"), mode)


def add_bytes_to_tar(tar: tarfile.TarFile, arcname: str, data: bytes) -> None:
    info = tarfile.TarInfo(arcname)
    info.size = len(data)
    info.mode = 0o600
    tar.addfile(info, io.BytesIO(data))


def make_backup_tar(path: Path, workspace: Path, names: list[str], settings: list[Path],
                    mp: Path, label: str) -> dict:
    entries = []
    for index, s in enumerate(settings):
        if is_reparse_point(s):
            raise ValueError(f"拒绝备份符号链接配置：{s}")
        existed = is_plain_file(s)
        entries.append({"path": str(s.resolve()), "arc": f"settings/{index}.json", "existed": existed})
    meta = {"workspace": str(workspace), "label": label, "settings_entries": entries,
            "had_manifest": mp.is_file()}
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    with tarfile.open(path, "w:gz") as tar:
        add_bytes_to_tar(tar, "meta.json", (json.dumps(meta, ensure_ascii=False, indent=2) + "\n").encode("utf-8"))
        for name in names:
            p = workspace / "hooks" / name
            if p.is_file() and not p.is_symlink():
                tar.add(p, arcname=f"hooks/{name}")
        for entry in entries:
            if entry["existed"]:
                tar.add(entry["path"], arcname=entry["arc"])
        if mp.is_file() and not mp.is_symlink():
            tar.add(mp, arcname="manifest.json")
    os.chmod(path, 0o600)
    return meta


def restore_settings_from(root: Path, entries: list[dict], workspace: Path,
                          allowed_paths: set[Path]) -> None:
    if not isinstance(entries, list):
        raise ValueError("备份 settings_entries 必须是列表")
    for entry in entries:
        if not isinstance(entry, dict) or not isinstance(entry.get("path"), str):
            raise ValueError("备份 settings_entries 含无效条目")
        dst = Path(entry["path"])
        if dst not in allowed_paths or not path_within(dst.resolve(), workspace.resolve()):
            raise ValueError(f"备份设置路径越界：{dst}")
        if is_reparse_point(dst):
            raise ValueError(f"拒绝恢复符号链接配置：{dst}")
        if entry.get("existed"):
            arc = safe_rel(str(entry.get("arc") or ""), label="备份成员")
            src = root / arc
            if not is_plain_file(src):
                raise ValueError(f"备份缺少配置文件：{arc}")
            atomic_copy(src, dst, mode=0o600)
        else:
            unlink_plain_file(dst)


def extract_backup(tar_path: Path, dest: Path) -> dict:
    with tarfile.open(tar_path, "r:gz") as tar:
        members = tar.getmembers()
        for member in members:
            target = (dest / member.name).resolve()
            if not target.is_relative_to(dest.resolve()):
                raise ValueError(f"备份成员路径越界：{member.name}")
            if member.issym() or member.islnk() or (not member.isfile() and not member.isdir()):
                raise ValueError(f"备份含非普通成员：{member.name}")
        tar.extractall(dest)
    meta_file = dest / "meta.json"
    if not meta_file.is_file():
        raise ValueError("备份缺少 meta.json")
    return json.loads(meta_file.read_text(encoding="utf-8"))


def build_plan(workspace: Path, script_dir: Path, explicit_settings: Path | None,
               with_preview: bool) -> tuple[dict, list[str]]:
    validate_state_dir(workspace)
    names = runtime_files(script_dir)
    hooks_dir = validate_hooks_dir(workspace)
    existing_settings_paths = [p for p in settings_targets(workspace, explicit_settings) if p.is_file()]
    for path in settings_targets(workspace, explicit_settings):
        if is_reparse_point(path):
            raise ValueError(f"拒绝符号链接配置：{path}")
    existing_data = [read_json(p) for p in existing_settings_paths]
    canonical = canonical_hooks(script_dir, existing_data, with_preview)

    changed_files, same_files = [], []
    for name in names:
        dst = hooks_dir / name
        src_hash = sha256(script_dir / name)
        cur_hash = file_hash(dst)
        if cur_hash == src_hash:
            same_files.append(name)
        else:
            changed_files.append(name)

    targets = settings_targets(workspace, explicit_settings)
    settings_plan = []
    removed_all, preserved_all = [], []
    for s in targets:
        before = read_json(s) if s.is_file() else {}
        merged, removed, preserved = merge_hooks(before, canonical)
        removed_all.extend(removed)
        preserved_all.extend(preserved)
        changed = merged != before
        settings_plan.append({"path": str(s), "before_data": before, "after_data": merged, "changed": changed})

    unmanaged = []
    if hooks_dir.is_dir():
        unmanaged = sorted(p.name for p in hooks_dir.iterdir()
                           if p.is_file() and p.suffix == ".py" and p.name not in names)

    legacy_removed = sorted({s for s in removed_all if s in LEGACY_SESSION_START})
    plan = {
        "workspace": str(workspace),
        "runtime_files_total": len(names),
        "files_to_change": changed_files,
        "files_unchanged": len(same_files),
        "unmanaged_hooks_kept": unmanaged,
        "settings_files": [s["path"] for s in settings_plan if s["changed"]],
        "settings_before_data": {s["path"]: s["before_data"] for s in settings_plan},
        "settings_after_data": {s["path"]: s["after_data"] for s in settings_plan},
        "removed_hook_commands": sorted(set(removed_all)),
        "legacy_hooks_removed": legacy_removed,
        "preserved_custom_hooks": sorted(set(preserved_all)),
    }
    return plan, names


def status_report(workspace: Path, script_dir: Path, explicit_settings: Path | None) -> dict:
    plan, names = build_plan(workspace, script_dir, explicit_settings, with_preview=False)
    settings_files = settings_targets(workspace, explicit_settings)
    stale, legacy_in_cfg, custom_registered = [], [], []
    for s in settings_files:
        if not s.is_file():
            continue
        data = read_json(s)
        for event, groups in (data.get("hooks") or {}).items():
            if not isinstance(groups, list):
                continue
            for group in groups:
                for item in group.get("hooks") or []:
                    cmd = item.get("command") if isinstance(item, dict) else None
                    script = command_script(cmd)
                    if script in KNOWN_HOOK_SCRIPTS:
                        if script in LEGACY_SESSION_START:
                            legacy_in_cfg.append(script)
                        if is_stale_path(cmd, workspace):
                            stale.append(str(cmd))
                    elif script:
                        custom_registered.append(script)
    mp = manifest_path(workspace)
    transaction = transaction_path(workspace)
    interrupted = None
    if transaction.is_file() and not mp.is_file():
        try:
            tx = json.loads(transaction.read_text(encoding="utf-8"))
            interrupted = {"path": str(transaction), "backup": tx.get("backup")}
        except (OSError, ValueError):
            interrupted = {"path": str(transaction), "backup": None}
    return {
        "workspace": str(workspace),
        "needs_upgrade": bool(plan["files_to_change"] or plan["legacy_hooks_removed"] or plan["settings_files"] or stale or interrupted),
        "runtime_files_total": len(names),
        "files_different_from_skill": plan["files_to_change"],
        "files_already_matching": plan["files_unchanged"],
        "unmanaged_hooks_kept": plan["unmanaged_hooks_kept"],
        "legacy_hooks_registered": sorted(set(legacy_in_cfg)),
        "stale_path_commands": stale,
        "custom_hooks_registered": sorted(set(custom_registered)),
        "has_upgrade_manifest": mp.is_file(),
        "interrupted_transaction": interrupted,
        "command_hint": ("save-mode --workspace <dir> hooks rollback --yes（恢复未完成升级）"
                         if interrupted else
                         "save-mode --workspace <dir> hooks upgrade（预览） / hooks upgrade --yes（执行）"),
    }


def rollback_conflicts(workspace: Path, manifest: dict) -> list[str]:
    conflicts = []
    for name, hashes in manifest.get("files", {}).items():
        cur = file_hash(workspace / "hooks" / name)
        if cur != hashes.get("before") and cur != hashes.get("after"):
            conflicts.append(f"hooks/{name}")
    for s_path, after_hash in (manifest.get("settings_after") or {}).items():
        cur = file_hash(Path(s_path))
        before_hash = (manifest.get("settings_before") or {}).get(s_path)
        if cur != after_hash and cur != before_hash:
            conflicts.append(s_path)
    return conflicts


def do_upgrade(workspace: Path, script_dir: Path, explicit_settings: Path | None,
               with_preview: bool, yes: bool) -> tuple[int, dict]:
    plan, names = build_plan(workspace, script_dir, explicit_settings, with_preview)
    result = {k: v for k, v in plan.items() if not k.startswith("settings_before") and not k.startswith("settings_after")}
    if not yes:
        result["dry_run"] = True
        return 0, result

    mp = manifest_path(workspace)
    tx = transaction_path(workspace)
    with install_lock(workspace / "assistant" / ".hooks" / "workspace-hooks.lock"):
        if tx.exists():
            if mp.exists():
                tx.unlink()  # final manifest committed; only transaction cleanup was interrupted
            else:
                return 1, {**result, "result": "refused", "reason": "存在未完成的升级事务，请先执行 hooks rollback --yes 恢复", "transaction": str(tx)}
        # 锁内重新计算，避免并发期间外部改动被覆盖
        plan, names = build_plan(workspace, script_dir, explicit_settings, with_preview)
        settings = settings_targets(workspace, explicit_settings)
        hooks_dir = validate_hooks_dir(workspace)
        for name in names:
            if is_reparse_point(hooks_dir / name):
                raise ValueError(f"拒绝覆盖符号链接钩子：{hooks_dir / name}")
        for path in settings:
            if is_reparse_point(path):
                raise ValueError(f"拒绝写入符号链接配置：{path}")
            if not path_within(path.resolve(), workspace.resolve()):
                raise ValueError(f"设置路径必须位于工作区内：{path}")

        stamp = dt.datetime.now().strftime("%Y%m%d-%H%M%S-%f")
        backup = workspace / "backups" / "workspace-hooks" / f"pre-upgrade-{stamp}.tar.gz"
        validate_backup_parent(workspace, backup)
        make_backup_tar(backup, workspace, names, settings, mp, "pre-upgrade")

        hooks_existed = hooks_dir.is_dir()
        before_hashes = {name: file_hash(hooks_dir / name) for name in names}
        after_hashes = {name: sha256(script_dir / name) for name in names}
        settings_before = {str(s): file_hash(s) for s in settings}
        settings_after_expected = {}
        for path in settings:
            before_data = plan["settings_before_data"][str(path)]
            after_data = plan["settings_after_data"][str(path)]
            settings_after_expected[str(path)] = (settings_hash(after_data) if after_data != before_data
                                                   else file_hash(path))
        version = ((script_dir.parent / "VERSION").read_text(encoding="utf-8").strip()
                   if (script_dir.parent / "VERSION").is_file() else "unknown")
        manifest = {
            "format": FORMAT,
            "version": version,
            "upgraded_at": dt.datetime.now().astimezone().isoformat(timespec="seconds"),
            "workspace": str(workspace),
            "backup": str(backup),
            "settings_files": [s.resolve().relative_to(workspace.resolve()).as_posix() for s in settings],
            "files": {name: {"before": before_hashes[name], "after": after_hashes[name]} for name in names},
            "settings_before": settings_before,
            "settings_after": settings_after_expected,
        }
        # Transaction manifest is durable before the first managed file changes.
        write_bytes(tx, (json.dumps({**manifest, "format": TRANSACTION_FORMAT}, ensure_ascii=False, indent=2) + "\n").encode("utf-8"), 0o600)
        try:
            hooks_dir.mkdir(parents=True, exist_ok=True)
            for name in names:
                src = script_dir / name
                dst = hooks_dir / name
                if file_hash(dst) != after_hashes[name]:
                    atomic_copy(src, dst, mode=stat.S_IMODE(src.stat().st_mode))
                    if file_hash(dst) != after_hashes[name]:
                        raise RuntimeError(f"写入后校验失败：{dst}")
            for path in settings:
                after_data = plan["settings_after_data"][str(path)]
                before_data = plan["settings_before_data"][str(path)]
                if after_data != before_data:
                    write_settings(path, after_data)
                    if sha256(path) != settings_after_expected[str(path)]:
                        raise RuntimeError(f"配置写入校验失败：{path}")
            manifest["settings_after"] = {str(s): file_hash(s) for s in settings}
            write_bytes(mp, (json.dumps(manifest, ensure_ascii=False, indent=2) + "\n").encode("utf-8"), 0o600)
            try:
                tx.unlink(missing_ok=True)
            except OSError:
                pass  # final manifest is authoritative; a stale transaction is harmless
        except BaseException as exc:
            try:
                with tempfile.TemporaryDirectory(prefix="hooks-upgrade-rollback-") as td:
                    root = Path(td).resolve()
                    meta = extract_backup(backup, root)
                    for name in names:
                        src = root / "hooks" / name
                        dst = hooks_dir / name
                        if is_reparse_point(dst):
                            raise ValueError(f"回滚拒绝符号链接钩子：{dst}")
                        if before_hashes[name] is None:
                            unlink_plain_file(dst)
                        elif is_plain_file(src):
                            atomic_copy(src, dst, mode=stat.S_IMODE(src.stat().st_mode))
                    restore_settings_from(root, meta["settings_entries"], workspace,
                                          {Path(p) for p in settings_before})
                    if not hooks_existed and hooks_dir.is_dir() and not any(hooks_dir.iterdir()):
                        hooks_dir.rmdir()
                tx.unlink(missing_ok=True)
                result["rolled_back"] = True
            except BaseException as rollback_exc:
                result["rolled_back"] = False
                result["rollback_error"] = str(rollback_exc)
                result["transaction"] = str(tx)
            result["error"] = str(exc)
            return 1, result

    result.update({
        "dry_run": False,
        "result": "upgraded",
        "backup": str(backup),
        "manifest": str(mp),
        "rollback_command": f"save-mode --workspace {workspace} hooks rollback --yes",
    })
    return 0, result


def do_rollback(workspace: Path, force: bool, yes: bool) -> tuple[int, dict]:
    mp = manifest_path(workspace)
    tx = transaction_path(workspace)
    if not yes:
        try:
            manifest, source = load_rollback_manifest(workspace)
            conflicts = rollback_conflicts(workspace, manifest)
        except (OSError, ValueError) as exc:
            return 1, {"result": "refused", "reason": str(exc)}
        if conflicts and not force:
            return 1, {"result": "refused", "reason": "升级后这些文件又被修改过，为保护改动拒绝回滚（确认放弃改动可加 --force）", "modified": conflicts}
        return 0, {"result": "dry-run", "backup": manifest.get("backup"),
                   "would_restore_files": len(manifest.get("files", {})),
                   "would_restore_settings": len(manifest.get("settings_files", []))}

    with install_lock(workspace / "assistant" / ".hooks" / "workspace-hooks.lock"):
        # Read and re-check inside the same lock used for the write.
        manifest, source = load_rollback_manifest(workspace)
        conflicts = rollback_conflicts(workspace, manifest)
        if conflicts and not force:
            return 1, {"result": "refused", "reason": "升级后这些文件又被修改过，为保护改动拒绝回滚（确认放弃改动可加 --force）", "modified": conflicts}
        backup = validate_rollback_manifest(workspace, manifest)
        names = list(manifest.get("files", {}).keys())
        settings = [Path(p) for p in manifest.get("settings_before", {}).keys()]
        stamp = dt.datetime.now().strftime("%Y%m%d-%H%M%S-%f")
        safety = workspace / "backups" / "workspace-hooks" / f"before-rollback-{stamp}.tar.gz"
        validate_backup_parent(workspace, safety)
        make_backup_tar(safety, workspace, names, settings, source, "before-rollback")

        with tempfile.TemporaryDirectory(prefix="hooks-rollback-") as td:
            root = Path(td).resolve()
            meta = extract_backup(backup, root)
            restored, removed_created = [], []
            for name, hashes in manifest.get("files", {}).items():
                dst = workspace / "hooks" / name
                src = root / "hooks" / name
                if is_reparse_point(dst):
                    raise ValueError(f"回滚拒绝符号链接钩子：{dst}")
                if hashes.get("before") is None:
                    unlink_plain_file(dst)
                    removed_created.append(name)
                else:
                    if not is_plain_file(src):
                        raise RuntimeError(f"回滚备份缺失：{name}")
                    atomic_copy(src, dst, mode=stat.S_IMODE(src.stat().st_mode))
                    if file_hash(dst) != hashes.get("before"):
                        raise RuntimeError(f"回滚校验失败：{dst}")
                    restored.append(name)

            restore_settings_from(root, meta["settings_entries"], workspace,
                                  {Path(p) for p in manifest.get("settings_before", {})})

            prev_manifest = root / "manifest.json"
            if meta.get("had_manifest") and is_plain_file(prev_manifest):
                atomic_copy(prev_manifest, mp, mode=0o600)
            else:
                unlink_plain_file(mp)
            try:
                tx.unlink(missing_ok=True)
            except OSError:
                pass

    return 0, {
        "result": "rolled_back",
        "restored_files": len(restored),
        "removed_created_files": removed_created,
        "safety_backup": str(safety),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("status", "upgrade", "rollback"), nargs="?", default="status")
    parser.add_argument("--workspace", type=Path, default=Path.cwd())
    parser.add_argument("--script-dir", type=Path, default=HERE, help=argparse.SUPPRESS)
    parser.add_argument("--settings", type=Path, help="指定配置文件（默认自动检测 .claude/settings*.json）")
    parser.add_argument("--with-preview", action="store_true", help="同时确保 SessionEnd 预览钩子已注册")
    parser.add_argument("--yes", action="store_true", help="实际执行；不带此参数只预览")
    parser.add_argument("--force", action="store_true", help="回滚时放弃升级后对这些文件的二次修改")
    parser.add_argument("--json", action="store_true", help="以 JSON 输出结果")
    args = parser.parse_args()

    workspace = args.workspace.expanduser().resolve()
    script_dir = args.script_dir.expanduser().resolve()
    if not workspace.is_dir():
        print(f"工作区不存在：{workspace}", file=sys.stderr)
        return 1
    try:
        if args.action == "status":
            code, data = 0, status_report(workspace, script_dir, args.settings)
        elif args.action == "upgrade":
            code, data = do_upgrade(workspace, script_dir, args.settings, args.with_preview, args.yes)
        else:
            code, data = do_rollback(workspace, args.force, args.yes)
    except (OSError, ValueError, RuntimeError, tarfile.TarError) as exc:
        print(f"workspace-hooks 失败：{exc}", file=sys.stderr)
        return 1

    if args.json:
        print(json.dumps(data, ensure_ascii=False, indent=2))
    elif args.action == "status":
        print(f"工作区：{data['workspace']}")
        print(f"需要升级：{'是' if data['needs_upgrade'] else '否'}（运行时脚本 {data['runtime_files_total']} 个，已一致 {data['files_already_matching']} 个）")
        if data["files_different_from_skill"]:
            print("与技能版本不同：", "、".join(data["files_different_from_skill"][:12]))
        if data["legacy_hooks_registered"]:
            print("注册中的旧版钩子：", "、".join(data["legacy_hooks_registered"]))
        if data["stale_path_commands"]:
            print("指向非当前工作区的钩子路径：")
            for item in data["stale_path_commands"]:
                print("  -", item)
        if data["unmanaged_hooks_kept"]:
            print("保留不动的自定义/非运行时脚本：", "、".join(data["unmanaged_hooks_kept"]))
        print(data["command_hint"])
    else:
        print(json.dumps(data, ensure_ascii=False, indent=2))
    return code


if __name__ == "__main__":
    raise SystemExit(main())
