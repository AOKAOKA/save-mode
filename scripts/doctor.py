#!/usr/bin/env python3
"""只读体检 Save Mode 技能、工作区和钩子状态。"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
SKILL_ROOT = HERE.parent
sys.path.insert(0, str(HERE))
from save_mode_stdio import ensure_utf8_stdio
ensure_utf8_stdio()
from save_mode_memory import default_memory_dir


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def data_needs_upgrade(workspace: Path, scripts: Path) -> bool:
    """无运行时差异时，若 settings 还注册着旧版钩子也提示升级。"""
    import importlib.util
    spec = importlib.util.spec_from_file_location("save_mode_workspace_hooks", scripts / "workspace-hooks.py")
    if not spec or not spec.loader:
        return False
    mod = importlib.util.module_from_spec(spec)
    try:
        spec.loader.exec_module(mod)
        return bool(mod.status_report(workspace, scripts, None).get("needs_upgrade"))
    except Exception:
        return False


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workspace", type=Path, default=Path.cwd())
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()
    workspace = args.workspace.resolve()
    errors, warnings, info = [], [], {}

    if sys.version_info < (3, 10):
        errors.append("Python 版本低于 3.10")
    info["python"] = sys.version.split()[0]
    info["seven_zip"] = bool(shutil.which("7z"))
    if not info["seven_zip"]:
        warnings.append("找不到 7z；备份和恢复不可用")

    manifest_path = SKILL_ROOT / "INSTALL-MANIFEST.json"
    manifest = None
    if manifest_path.is_file():
        try:
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            errors.append(f"安装清单损坏：{exc}")
    else:
        warnings.append("缺少 INSTALL-MANIFEST.json；安全卸载能力不可用")
    if isinstance(manifest, dict) and manifest.get("format") == "save-mode-skill-install-v1":
        listed = {item.get("path"): item for item in manifest.get("files", [])
                  if isinstance(item, dict) and isinstance(item.get("path"), str)}
        missing, modified = [], []
        for rel, item in listed.items():
            path = SKILL_ROOT / rel
            if not path.is_file() or path.is_symlink():
                missing.append(rel)
            elif sha256(path) != item.get("sha256"):
                modified.append(rel)
        info["manifest_files"] = len(listed)
        info["missing"] = missing
        info["modified"] = modified
        if missing or modified:
            errors.append(f"技能文件缺失 {len(missing)} 个、修改 {len(modified)} 个")
    elif manifest is not None:
        errors.append("安装清单格式不受支持")

    handoff = workspace / "assistant" / "HANDOFF.md"
    info["handoff"] = str(handoff)
    if not handoff.is_file():
        warnings.append("工作区缺少 assistant/HANDOFF.md")

    memory = default_memory_dir(workspace)
    candidates = [p for p in (workspace / "memory", workspace / "assistant" / "memory")
                  if p.is_dir()]
    info["memory_dir"] = str(memory)
    info["memory_candidates"] = [str(p) for p in candidates]
    if len(candidates) > 1:
        warnings.append("发现多个记忆目录；默认优先 memory/，可用 --memory-dir 指定")

    hooks = workspace / "hooks"
    hook_info = {"exact": [], "modified": [], "unknown": []}
    if hooks.is_dir():
        known = {}
        for path in HERE.glob("*.py"):
            known[path.name] = sha256(path)
        for path in hooks.glob("*.py"):
            if path.name in known:
                hook_info["exact" if sha256(path) == known[path.name] else "modified"].append(path.name)
            else:
                hook_info["unknown"].append(path.name)
        non_runtime = {"selftest.py", "install.py", "uninstall.py", "backup.py", "restore.py",
                       "doctor.py", "memory-write.py", "memory-review.py", "workspace-hooks.py"}
        runtime_modified = [n for n in hook_info["modified"] if n not in non_runtime]
        hook_info["non_runtime_differences"] = [n for n in hook_info["modified"] if n in non_runtime]
        hook_info["runtime_modified"] = runtime_modified
        if runtime_modified:
            warnings.append("工作区含修改过的运行时钩子： " + ", ".join(runtime_modified))
    info["hooks"] = hook_info

    for rel in (".claude/settings.local.json", ".claude/settings.json"):
        path = workspace / rel
        if path.is_file():
            try:
                json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError) as exc:
                errors.append(f"配置 JSON 无效：{path}（{exc}）")

    result = {"ok": not errors, "errors": errors, "warnings": warnings, "info": info}
    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        print(f"Python：{info['python']}；7z：{'OK' if info['seven_zip'] else '缺失'}")
        print(f"技能清单：{info.get('manifest_files', 0)} 个文件")
        print(f"工作区：{workspace}")
        print(f"记忆目录：{memory}")
        for warning in warnings:
            print(f"WARN {warning}")
        if hook_info.get("runtime_modified") or data_needs_upgrade(workspace, HERE):
            print(f"提示：升级工作区钩子可运行 save-mode --workspace {workspace} hooks upgrade（默认预览，加 --yes 执行）")
        for error in errors:
            print(f"ERROR {error}")
        print("结果：" + ("OK" if not errors else "FAILED"))
    return 1 if errors else 0


if __name__ == "__main__":
    raise SystemExit(main())
