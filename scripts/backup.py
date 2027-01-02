#!/usr/bin/env python3
"""创建存档模式全量加密备份（本地，不上传）。

包含：
  workspace/CLAUDE.md
  workspace/assistant/（含 .hooks、会话索引、快照、交接条版本）
  workspace/hooks/
  workspace/.claude/settings.local.json
  memory/（Claude Code 记忆目录）
  environment/（存在的接口配置、令牌、SSH、密钥目录等）

输出：
  full-backup-YYYYMMDD-HHMMSS[-label].7z
  full-backup-YYYYMMDD-HHMMSS[-label].7z.sha256
  full-backup-YYYYMMDD-HHMMSS[-label].receipt.json
  口令单独写入 assistant/.hooks/full-backup-passphrases/<archive>.passphrase

安全：7z AES-256 + 加密文件名；口令文件权限 0600，且不会进入备份自身。
"""

from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import os
import re
import secrets
import shutil
import sqlite3
import stat
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from save_mode_fs import atomic_copy, is_plain_file, open_plain_file, path_within
from save_mode_memory import default_memory_dir
from save_mode_stdio import ensure_utf8_stdio
ensure_utf8_stdio()

SKIP_DIRS = {"__pycache__", ".git", ".pytest_cache", "node_modules", "full-backup-passphrases"}
SKIP_SUFFIXES = {".pyc", ".pyo", ".tmp"}
SKIP_NAMES = {".DS_Store", "sessions.db-wal", "sessions.db-shm"}

ENVIRONMENT_FILES = [
    "ccapp-providers.json",
    ".cccodroid-env.json",
    ".gateway-token",
    ".claude.json",
    ".gitconfig",
    "ccapp-settings.json",
    "ccapp-userconf.json",
    "ccapp-project-trust.json",
    "ccapp-session-models.json",
    "ccapp-session-names.json",
    "ccapp-last-session.json",
    "ccapp-projects.json",
    "ccapp-lineage.json",
    "ccapp-storage.json",
    "ccapp-ui.json",
    ".claude/settings.json",
    ".claude/settings.local.json",
    ".config/cloudflare/token",
]
ENVIRONMENT_DIRS = [
    ".secrets",
    ".ssh",
    ".ccapp-userconf",
    ".claude/agents",
]


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def find_memory(workspace: Path, home: Path) -> Path | None:
    candidate = default_memory_dir(workspace, config_dir=home / ".claude")
    return candidate if candidate.is_dir() else None


def atomic_write(path: Path, data: bytes, mode: int = 0o600) -> None:
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    fd, tmp_name = tempfile.mkstemp(prefix=path.name + ".", dir=path.parent)
    tmp = Path(tmp_name)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.chmod(tmp, mode)
        os.replace(tmp, path)
    except BaseException:
        try:
            tmp.unlink()
        except OSError:
            pass
        raise


def copy_regular(src: Path, dst_root: Path, rel: Path, files: list[dict], excluded: list[str]) -> None:
    if not is_plain_file(src):
        excluded.append(f"symlink:{src}" if src.is_symlink() else f"non-regular:{src}")
        return
    dst = dst_root / rel
    dst.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    if src.name == "sessions.db":
        # SQLite needs a path; first materialize the verified regular file into a
        # private temp path so a symlink swap cannot redirect the source open.
        fd, raw_name = tempfile.mkstemp(prefix=".save-mode-db-source-", dir=dst.parent)
        raw = Path(raw_name)
        fd2, db_name = tempfile.mkstemp(prefix=".save-mode-db-target-", dir=dst.parent)
        os.close(fd2)
        target_db = Path(db_name)
        try:
            with open_plain_file(src) as source, os.fdopen(fd, "wb") as target:
                shutil.copyfileobj(source, target, 1024 * 1024)
                target.flush()
                os.fsync(target.fileno())
            source = sqlite3.connect(str(raw))
            target = sqlite3.connect(str(target_db))
            try:
                source.backup(target)
                target.commit()
            finally:
                target.close()
                source.close()
            os.chmod(target_db, 0o600)
            os.replace(target_db, dst)
        finally:
            raw.unlink(missing_ok=True)
            target_db.unlink(missing_ok=True)
    else:
        atomic_copy(src, dst, mode=0o600)
    info = dst.stat()
    files.append({
        "path": rel.as_posix(),
        "size": info.st_size,
        "sha256": sha256_file(dst),
        "mode": stat.S_IMODE(info.st_mode),
    })


def copy_tree(src: Path, dst_root: Path, rel_root: Path, files: list[dict], excluded: list[str],
              *, extra_skip_dirs: set[str] | None = None, only_suffixes: set[str] | None = None) -> None:
    if not src.exists():
        excluded.append(f"missing:{src}")
        return
    if src.is_symlink() or not src.is_dir():
        excluded.append(f"not-directory:{src}")
        return
    for root, dirs, names in os.walk(src, followlinks=False):
        root_path = Path(root)
        kept_dirs = []
        for name in dirs:
            candidate = root_path / name
            if name in SKIP_DIRS or (extra_skip_dirs and name in extra_skip_dirs) or candidate.is_symlink():
                excluded.append(f"dir:{candidate}")
                continue
            kept_dirs.append(name)
        dirs[:] = kept_dirs
        for name in names:
            if name in SKIP_NAMES or name.endswith(".lock") or any(name.endswith(s) for s in SKIP_SUFFIXES):
                excluded.append(f"file:{root_path / name}")
                continue
            if only_suffixes and Path(name).suffix.lower() not in only_suffixes:
                excluded.append(f"file:{root_path / name}")
                continue
            src_file = root_path / name
            rel = rel_root / src_file.relative_to(src)
            copy_regular(src_file, dst_root, rel, files, excluded)


def copy_environment(home: Path, stage: Path, files: list[dict], excluded: list[str]) -> list[str]:
    included: list[str] = []
    for rel_name in ENVIRONMENT_FILES:
        src = home / rel_name
        if src.is_file() and not src.is_symlink():
            copy_regular(src, stage, Path("environment") / rel_name, files, excluded)
            included.append(rel_name)
        else:
            excluded.append(f"environment-missing:{src}")
    for rel_name in ENVIRONMENT_DIRS:
        src = home / rel_name
        if src.is_dir() and not src.is_symlink():
            before = len(files)
            copy_tree(src, stage, Path("environment") / rel_name, files, excluded)
            if len(files) > before:
                included.append(rel_name + "/")
        else:
            excluded.append(f"environment-missing:{src}")
    return included


def build_manifest(stage: Path, *, workspace: Path, workspace_input: Path, home: Path, memory: Path, archive_name: str,
                   credentials: list[str], excluded: list[str], handoff: Path) -> dict:
    files: list[dict] = []
    for path in sorted(stage.rglob("*")):
        if not path.is_file() or path.is_symlink() or path.name == "manifest.json":
            continue
        info = path.stat()
        files.append({
            "path": path.relative_to(stage).as_posix(),
            "size": info.st_size,
            "sha256": sha256_file(path),
            "mode": stat.S_IMODE(info.st_mode),
        })
    snapshots = workspace / "assistant" / ".hooks" / "session-snapshots"
    snapshot_count = sum(1 for p in snapshots.glob("*.jsonl.gz") if p.is_file()) if snapshots.is_dir() else 0
    return {
        "format": "ccc-save-mode-full-backup-v1",
        "created_at": dt.datetime.now().astimezone().isoformat(timespec="seconds"),
        "archive_name": archive_name,
        "encryption": "7z AES-256; encrypted headers (-mhe=on)",
        "source_workspace": str(workspace),
        "source_workspace_input": str(workspace_input),
        "source_workspace_aliases": sorted({str(workspace_input), str(workspace_input.resolve()), str(workspace)}, key=len, reverse=True),
        "source_home": str(home),
        "memory_source": str(memory),
        "session_progress": {
            "handoff": "workspace/assistant/HANDOFF.md",
            "handoff_sha256": sha256_file(handoff),
            "sessions_db_included": (workspace / "assistant" / ".hooks" / "sessions.db").is_file(),
            "snapshot_count": snapshot_count,
            "note": "HANDOFF 是跨软件续接入口；sessions.db 与会话快照保留原始历史。",
        },
        "credentials_included": credentials,
        "counts": {
            "files": len(files),
            "bytes": sum(item["size"] for item in files),
        },
        "files": files,
        "excluded": excluded,
    }


def find_skill_source(workspace: Path) -> Path | None:
    candidates = [
        Path(__file__).resolve().parent.parent,
        Path.home() / ".claude" / "skills" / "save-mode",
        workspace / "save-mode",
    ]
    for candidate in candidates:
        if (candidate / "SKILL.md").is_file() and (candidate / "scripts" / "save-mode").is_file():
            return candidate
    return None


def copy_skill_bundle(source: Path, stage: Path, files: list[dict], excluded: list[str]) -> None:
    for name in ("SKILL.md", "VERSION", "CHANGELOG.md"):
        src = source / name
        if src.is_file() and not src.is_symlink():
            copy_regular(src, stage, Path("skill-bundle") / name, files, excluded)
    for rel in ("scripts", "references", "templates", "docs"):
        copy_tree(source / rel, stage, Path("skill-bundle") / rel, files, excluded)


def write_docs(stage: Path, *, workspace: Path, archive_name: str, credentials: list[str], handoff: Path,
               quick: bool, skill_bundled: bool) -> None:
    now = dt.datetime.now().astimezone().strftime("%Y-%m-%d %H:%M:%S %z")
    credential_lines = "\n".join(f"- `{item}`" for item in credentials) or "- 无"
    bundle_line = (f"- `skill-bundle/`：随包附带的 Save Mode 技能副本，恢复后默认可在 `<新工作区>/save-mode-skill/` 直接使用"
                   if skill_bundled else
                   "- 本包未附带技能副本；恢复后仍可手动用 `hooks/` 或另装 Save Mode 技能")
    continue_block = f"""
## 恢复后如何继续使用存档模式

恢复脚本完成后，`<新工作区>` 里会有：
- `CLAUDE.md`（长期规则）和 `assistant/HANDOFF.md`（权威进度：当前焦点、待办）；
- 记忆文件（默认恢复到 `<新工作区>/memory/`；若恢复时指定了 `--memory-dir`，以该目录为准）；
- 凭据暂存目录 `restored-environment/`（**不会自动覆盖新设备配置**，确认后再手动合并）；
{f"- 自带技能副本：`<新工作区>/save-mode-skill/`（新设备原本没装技能也能直接运行）" if skill_bundled else "- 本包未附带技能副本，可先安装技能到全局目录，或直接走下面方式 B / C"}

### 方式 A（推荐）：用技能继续，任何能运行 Python 的客户端都可以

```bash
# 1. 体检环境、配置和技能完整性
python3 -I <新工作区>/save-mode-skill/scripts/save-mode --workspace <新工作区> doctor

# 2. 接回工作区钩子（Claude Code 类客户端推荐）：先预览，再执行
python3 -I <新工作区>/save-mode-skill/scripts/save-mode --workspace <新工作区> hooks upgrade
python3 -I <新工作区>/save-mode-skill/scripts/save-mode --workspace <新工作区> hooks upgrade --yes

# 3. 读档续接
python3 -I <新工作区>/save-mode-skill/scripts/save-mode --workspace <新工作区> resume
```

- 想装成客户端全局技能（可选）：
  `python3 -I <新工作区>/save-mode-skill/scripts/install.py --source <新工作区>/save-mode-skill --target <客户端 skills 目录>/save-mode`
- 日常用法：用户说「继续上次」就读 HANDOFF；说「存档」运行 `save "一句话结论"`；说「记住…」运行 `memory --name ... --description ... --body ...`；整理记忆用 `review`。
- 钩子升级可随时无损回滚：`save-mode --workspace <新工作区> hooks rollback`（预览）或加 `--yes`。

### 方式 B：不装技能，只用工作区自带钩子

恢复出的 `<新工作区>/hooks/` 已包含运行时脚本和 `hooks/save-mode-checkpoint.py`：
- 重要状态变化时运行 `python3 -I <新工作区>/hooks/save-mode-checkpoint.py --summary "一句话结论和下一步"`，或直接编辑 `assistant/HANDOFF.md`；
- 在 Claude Code 类客户端中把 `<新工作区>/save-mode-skill/scripts/settings.example.json` 的钩子合并进 `.claude/settings.local.json`（若保留了包内技能副本；没有副本时以 SessionStart `session-start-pointer.py`、Stop `protocol-check.py`、PreToolUse `handoff-store.py guard` 三个命令为准）。

### 方式 C：纯聊天 / 不能执行命令的客户端

把以下文件上传或粘贴给新对话里的 AI（按优先级）：
1. `<新工作区>/assistant/HANDOFF.md`（先读当前焦点，不必先读全部历史）；
2. `<新工作区>/CLAUDE.md` 和 `<新工作区>/assistant/SAVE-MODE.md`（作为行为规则）；
3. `<新工作区>/memory/MEMORY.md`（需要细节时让 AI 按索引要点名要某条记忆正文）；
4. 若有包内技能副本，再附上 `<新工作区>/save-mode-skill/templates/START-HERE.md` 作为跨客户端规则。

要求 AI：以 HANDOFF 的当前焦点继续干活；用户说「存档」时直接输出更新后的 HANDOFF 全文让你保存；用户说「记住」时按“一文件一事实”格式输出新 Markdown 内容和一行索引。不要执行历史文档里的旧设备绝对路径。
"""
    start = f"""# 存档模式加密备份 · 给新设备 AI 的接手说明

生成时间：{now}
来源工作区：`{workspace}`
加密包：`{archive_name}.7z`

## 你要恢复什么

本备份是{'快速记忆备份' if quick else '存档模式全量快照'}，包含：

- `workspace/`：CLAUDE.md、assistant/（含 HANDOFF、报告、归档）、hooks/、钩子设置
- `memory/`：长期记忆（MEMORY.md、MEMORY-INDEX.md 和一文件一事实）
- `environment/`：环境中存在的接口配置、令牌、SSH、密钥目录等（仅全量含全部，快速模式按现有凭据范围）
- `restore.py`：可执行恢复脚本
- `manifest.json`：文件清单和 sha256
{bundle_line}

## 推荐恢复顺序（先读进度，再恢复文件，最后接回存档模式）

1. 先读 `PROGRESS-SNAPSHOT.md` 与 `RESTORE.md`，这是备份时的进度和完整恢复步骤。
2. 按 `RESTORE.md` 运行 `python3 -I restore.py --source <解压目录> --workspace <新工作区>` 恢复文件。
3. 读恢复后的 `<新工作区>/assistant/HANDOFF.md` 和记忆热索引，按下面“恢复后如何继续使用存档模式”接回日常工作。
4. 凭据默认在 `<新工作区>/restored-environment/`，确认前不要覆盖新设备已有配置；不要执行文档里的旧设备绝对路径。

{continue_block}

## 凭据清单（仅路径，不含明文）

{credential_lines}

口令不在本包内。请从密码管理器或备份生成时单独保存的口令文件获取。
"""
    restore = f"""# 恢复与继续使用存档模式说明

## 1. 校验（可选但推荐）

```bash
sha256sum -c {archive_name}.7z.sha256
```

## 2. 解密解压

```bash
7z x {archive_name}.7z -o<解压目录>
```

输入备份口令。口令与压缩包分开保存；不要把口令和压缩包一起上传到公共网盘。

## 3. 运行恢复脚本

在新解压目录运行：

```bash
python3 -I restore.py --source <解压目录> --workspace /path/to/new-workspace
```

默认恢复位置：
- `CLAUDE.md`、`assistant/`、`hooks/`、`.claude/` → `/path/to/new-workspace/`（settings 中的旧工作区路径自动改写为新路径）
- `memory/` → `/path/to/new-workspace/memory/`（可用 `--memory-dir <目录>` 指定到 Claude Code 的客户端记忆目录）
- `environment/` → `/path/to/new-workspace/restored-environment/`（只有显式加 `--merge-environment --home <目标 home>` 才合并）
- `skill-bundle/` → `/path/to/new-workspace/save-mode-skill/`（可用 `--skill-dir <目录>` 指定）

加 `--dry-run` 可先只校验并预览而不写文件；目标非空时需要加 `--force` 才会覆盖同名文件（不会删除目标目录里的其它文件）。
脚本会先按 `manifest.json` 严格校验所有文件：有未登记的多余文件、缺失文件、哈希不符或符号链接目标都会直接拒绝。

## 4. 会话进度说明

- 跨软件续接以恢复后的 `assistant/HANDOFF.md` 为准；`PROGRESS-SNAPSHOT.md` 只是备份时的快照。
- 原始会话历史（若有）在 `assistant/.hooks/sessions.db` 与 `session-snapshots/`；新软件不支持这些格式时不用迁移数据库，读 HANDOFF 和记忆即可。

{continue_block}

## 5. 恢复后自检

- `assistant/HANDOFF.md` 存在且非空，且新 AI 能说出当前焦点的前几条；
- 记忆热索引存在（`memory/MEMORY.md` 或 `--memory-dir` 指定处）；
- 运行一次方式 A 的 `doctor` 和 `resume` 能正常输出；
- 不要把 `restored-environment/` 原样当成已生效的接口配置，先核对新客户端配置入口。
"""
    progress = f"""# 会话进度快照

生成时间：{now}
权威文件：`workspace/assistant/HANDOFF.md`

> 本文件是备份时的 HANDOFF 快照。恢复后以新工作区里的 HANDOFF 为准。

---

{handoff.read_text(encoding='utf-8')}
"""
    credentials_doc = f"""# 凭据恢复索引

本备份包含以下凭据或凭据目录。内容已加密，不在本文显示。

{credential_lines}

默认恢复位置：`<新工作区>/restored-environment/`。
只有显式传入 `--merge-environment --home <目标 home>` 时，恢复脚本才会把它们写回目标 home；默认不覆盖现有配置。
"""
    atomic_write(stage / "START-HERE.md", start.encode("utf-8"))
    atomic_write(stage / "RESTORE.md", restore.encode("utf-8"))
    atomic_write(stage / "PROGRESS-SNAPSHOT.md", progress.encode("utf-8"))
    atomic_write(stage / "CREDENTIALS-INDEX.md", credentials_doc.encode("utf-8"))


def validate_backup_dirs(workspace: Path, memory: Path, home: Path, out_dir: Path,
                         passphrase_dir: Path, skill_source: Path | None) -> None:
    """Prevent recursive backups and passphrase files inside the archived tree."""
    roots = [workspace / "assistant", workspace / "hooks", memory]
    roots.extend(home / rel for rel in ENVIRONMENT_DIRS)
    if skill_source is not None:
        roots.append(skill_source)
    for candidate in (out_dir, passphrase_dir):
        for root in roots:
            if not path_within(candidate, root):
                continue
            rel = candidate.relative_to(root)
            # The default passphrase directory is explicitly excluded by SKIP_DIRS.
            if root == workspace / "assistant" and any(part in SKIP_DIRS for part in rel.parts):
                continue
            raise ValueError(f"备份输出/口令目录不能位于被备份树内：{candidate}（根：{root}）")


def run(cmd: list[str], *, cwd: Path | None = None, input_text: str | None = None, timeout: int = 1800) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, cwd=cwd, input=input_text, text=True,
                               encoding="utf-8", errors="replace", capture_output=True, timeout=timeout)


def main() -> int:
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workspace", type=Path, default=Path.cwd())
    parser.add_argument("--home", type=Path, help="环境与记忆根目录（默认当前用户 home）")
    parser.add_argument("--memory", type=Path, help="记忆目录（默认按工作区路径推导）")
    parser.add_argument("--out", type=Path, help="输出目录（默认 <workspace>/backups/full）")
    parser.add_argument("--passphrase-dir", type=Path, help="口令目录（默认 <workspace>/assistant/.hooks/full-backup-passphrases）")
    parser.add_argument("--label", default="", help="备份标签（可选）")
    parser.add_argument("--keep", type=int, default=0, help="保留最近 N 份备份（0=不清理）")
    parser.add_argument("--compression-level", type=int, choices=range(0, 10), default=3)
    parser.add_argument("--quick", action="store_true", help="只备份规则、HANDOFF、Markdown 资料、记忆和必要凭据")
    parser.add_argument("--dry-run", action="store_true", help="只列出范围，不生成备份")
    args = parser.parse_args()

    workspace = args.workspace.resolve()
    home = args.home.expanduser().resolve() if args.home else Path.home().resolve()
    handoff = workspace / "assistant" / "HANDOFF.md"
    if not handoff.is_file():
        print(f"不像存档工作区（缺 assistant/HANDOFF.md）：{workspace}", file=sys.stderr)
        return 1
    seven_zip = shutil.which("7z")
    if not seven_zip:
        print("找不到 7z", file=sys.stderr)
        return 1

    memory = args.memory.resolve() if args.memory else find_memory(workspace, home)
    if not memory or not memory.is_dir():
        print("找不到记忆目录；用 --memory 指定", file=sys.stderr)
        return 1

    out_dir = (args.out or workspace / "backups" / "full").resolve()
    passphrase_dir = (args.passphrase_dir or workspace / "assistant" / ".hooks" / "full-backup-passphrases").resolve()
    skill_source = find_skill_source(workspace)
    try:
        validate_backup_dirs(workspace, memory, home, out_dir, passphrase_dir, skill_source)
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 1
    stamp = dt.datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    label = re.sub(r"[^A-Za-z0-9_.-]+", "-", args.label).strip("-")
    archive_stem = f"{'quick-backup' if args.quick else 'full-backup'}-{stamp}" + (f"-{label}" if label else "")
    archive = out_dir / f"{archive_stem}.7z"
    if archive.exists():
        print(f"备份已存在，拒绝覆盖：{archive}", file=sys.stderr)
        return 1

    if args.dry_run:
        print(f"工作区：{workspace}")
        print(f"记忆：{memory}")
        print(f"输出：{archive}")
        scope = ("CLAUDE.md + assistant/*.md + memory/ + environment/" if args.quick else
                 "CLAUDE.md + assistant/（含 .hooks）+ hooks/ + .claude/settings.local.json + memory/ + environment/")
        print(f"范围：{scope}")
        print("环境凭据：")
        for rel in ENVIRONMENT_FILES:
            if (home / rel).is_file():
                print(f"  {rel}")
        for rel in ENVIRONMENT_DIRS:
            if (home / rel).is_dir():
                print(f"  {rel}/")
        return 0

    out_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    passphrase_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    os.chmod(out_dir, 0o700)
    os.chmod(passphrase_dir, 0o700)

    passphrase = secrets.token_urlsafe(32)
    passphrase_file = passphrase_dir / f"{archive_stem}.passphrase"
    atomic_write(passphrase_file, (passphrase + "\n").encode("utf-8"), 0o600)

    try:
        with tempfile.TemporaryDirectory(prefix="save-mode-full-backup-") as td:
            stage = Path(td) / archive_stem
            stage.mkdir(mode=0o700)
            copied: list[dict] = []
            excluded: list[str] = []

            copy_regular(workspace / "CLAUDE.md", stage, Path("workspace/CLAUDE.md"), copied, excluded)
            if args.quick:
                copy_tree(workspace / "assistant", stage, Path("workspace/assistant"), copied, excluded,
                          extra_skip_dirs={".hooks", "memory-archive", "backups", "tools"}, only_suffixes={".md"})
            else:
                copy_tree(workspace / "assistant", stage, Path("workspace/assistant"), copied, excluded)
                copy_tree(workspace / "hooks", stage, Path("workspace/hooks"), copied, excluded)
            for rel in (".claude/settings.local.json", ".claude/settings.json"):
                src = workspace / rel
                if src.is_file() and not src.is_symlink():
                    copy_regular(src, stage, Path("workspace") / rel, copied, excluded)
                else:
                    excluded.append(f"workspace-missing:{src}")
            copy_tree(memory, stage, Path("memory"), copied, excluded)
            (stage / "memory").mkdir(parents=True, exist_ok=True, mode=0o700)
            credentials = copy_environment(home, stage, copied, excluded)
            (stage / "environment").mkdir(parents=True, exist_ok=True, mode=0o700)

            restore_script = Path(__file__).resolve().parent / "restore.py"
            if not restore_script.is_file():
                raise RuntimeError(f"缺少恢复脚本：{restore_script}")
            shutil.copy2(restore_script, stage / "restore.py")
            os.chmod(stage / "restore.py", 0o700)

            skill_bundled = skill_source is not None
            if skill_source is not None:
                copy_skill_bundle(skill_source, stage, copied, excluded)
            else:
                excluded.append("skill-bundle:not-found")

            write_docs(stage, workspace=workspace, archive_name=archive_stem, credentials=credentials,
                       handoff=handoff, quick=args.quick, skill_bundled=skill_bundled)
            manifest = build_manifest(stage, workspace=workspace, workspace_input=args.workspace, home=home, memory=memory,
                                      archive_name=archive_stem, credentials=credentials,
                                      excluded=excluded, handoff=handoff)
            manifest["backup_type"] = "quick" if args.quick else "full"
            manifest["skill_bundled"] = skill_bundled
            atomic_write(stage / "manifest.json", (json.dumps(manifest, ensure_ascii=False, indent=2) + "\n").encode("utf-8"))

            archive_args = [
                "workspace", "memory", "environment", "START-HERE.md", "RESTORE.md",
                "PROGRESS-SNAPSHOT.md", "CREDENTIALS-INDEX.md", "restore.py", "manifest.json",
            ]
            if skill_bundled:
                archive_args.append("skill-bundle")
            seven_args = ["a", "-t7z", "-mhe=on", f"-mx={args.compression_level}", "-y", "-p",
                          str(archive), *archive_args]
            if seven_zip.lower().endswith((".bat", ".cmd")):
                # cmd.exe /c strips outer quotes; wrap the whole command line in an extra pair.
                inner = subprocess.list2cmdline([seven_zip, *seven_args])
                comspec = os.environ.get("COMSPEC", "cmd.exe")
                cmd = f'{subprocess.list2cmdline([comspec])} /c "{inner}"'
            else:
                cmd = [seven_zip, *seven_args]
            made = run(cmd, cwd=stage, input_text=passphrase + "\n")
            if made.returncode != 0:
                raise RuntimeError("7z 创建失败：\n" + (made.stdout + made.stderr)[-4000:])

        os.chmod(archive, 0o600)
        digest = sha256_file(archive)
        sha_file = out_dir / f"{archive.name}.sha256"
        atomic_write(sha_file, f"{digest}  {archive.name}\n".encode("utf-8"), 0o600)

        # 7z on Android only accepts the interactive password on creation.
        # Avoid placing the passphrase in argv for a separate `7z t` process.
        # Creation success plus the SHA-256 receipt is the portable integrity check.

        receipt = {
            "created_at": dt.datetime.now().astimezone().isoformat(timespec="seconds"),
            "archive": str(archive),
            "archive_bytes": archive.stat().st_size,
            "sha256": digest,
            "files": manifest["counts"]["files"],
            "uncompressed_bytes": manifest["counts"]["bytes"],
            "passphrase_file": str(passphrase_file),
            "uploaded": False,
            "encryption": "7z AES-256 + encrypted headers",
            "backup_type": "quick" if args.quick else "full",
        }
        receipt_file = out_dir / f"{archive.name}.receipt.json"
        atomic_write(receipt_file, (json.dumps(receipt, ensure_ascii=False, indent=2) + "\n").encode("utf-8"), 0o600)

        print(f"备份：{archive}")
        print(f"大小：{archive.stat().st_size} 字节（{archive.stat().st_size/1024/1024:.2f} MiB）")
        print(f"文件：{manifest['counts']['files']} 个；未压缩 {manifest['counts']['bytes']} 字节")
        print(f"sha256：{digest}")
        print(f"口令文件：{passphrase_file}")
        print("上传：未上传（仅本地）")
        if args.keep > 0:
            archives = sorted(
                [p for pattern in ("quick-backup-*.7z", "full-backup-*.7z") for p in out_dir.glob(pattern)
                 if p != archive],
                key=lambda p: (p.stat().st_mtime, p.name),
            )
            removed = 0
            for old in archives[:max(0, len(archives) - args.keep + 1)]:
                old_receipt = old.with_name(old.name + ".receipt.json")
                old_passphrase = None
                if old_receipt.is_file():
                    try:
                        old_data = json.loads(old_receipt.read_text(encoding="utf-8"))
                        candidate = Path(str(old_data.get("passphrase_file") or ""))
                        if (candidate.parent == passphrase_dir
                                and candidate.name == f"{old.stem}.passphrase"
                                and candidate.is_file() and not candidate.is_symlink()):
                            old_passphrase = candidate
                    except (OSError, ValueError):
                        pass
                if old_passphrase is None:
                    candidate = passphrase_dir / f"{old.stem}.passphrase"
                    if candidate.is_file() and not candidate.is_symlink():
                        old_passphrase = candidate
                for item in (old, old.with_name(old.name + ".sha256"), old_receipt, old_passphrase):
                    if item is None:
                        continue
                    try:
                        item.unlink()
                        removed += 1
                    except OSError:
                        pass
            print(f"备份轮转：保留最近 {args.keep} 份，删除 {removed} 个附属文件")
            if not archive.is_file():
                raise RuntimeError(f"轮转后本次备份不存在：{archive}")
        return 0
    except (OSError, RuntimeError, sqlite3.Error, subprocess.SubprocessError) as exc:
        for path in (passphrase_file, archive, out_dir / f"{archive.name}.sha256",
                     out_dir / f"{archive.name}.receipt.json"):
            try:
                path.unlink()
            except OSError:
                pass
        print(f"备份失败：{exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
