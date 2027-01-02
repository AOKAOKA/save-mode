# Save Mode · 记忆管家

[简体中文](README.md) | [English](README.en.md)

一个可安装的跨会话存档技能：用普通 Markdown 保存当前焦点、待办、长期记忆和备份，不依赖专有客户端。

**会话是草稿纸，工作区是存档点；会话可换，状态不换。**

> 当前版本 **v1.7.5**：104 项离线回归，Linux / C locale / Windows 原生与 DSH 桌面端实测通过。本轮重点加固了回滚路径与符号链接安全、升级崩溃事务、备份递归与口令轮换、恢复权限与回滚、UTF-8 stdin 和 Windows 启动器。

## 安装为技能

Claude Code：

```bash
python3 scripts/install.py --source . --target ~/.claude/skills/save-mode
```

Windows：

```powershell
python scripts\install.py --source . --target "$env:USERPROFILE\.claude\skills\save-mode"
```

安装器会生成 `INSTALL-MANIFEST.json`，供安全卸载和设置恢复使用。

新会话中可使用：
```text
/save-mode resume
/save-mode save 完成登录页，下一步接接口
/save-mode memory --name project-state --description 项目当前状态 --body 确认过的事实
/save-mode review
/save-mode doctor
/save-mode maintain
/save-mode backup --quick
/save-mode backup
/save-mode restore
/save-mode hooks status
/save-mode hooks upgrade
```

其他支持 Agent Skills 的客户端按相同目录结构安装；不支持技能的客户端仍可直接运行 `scripts/` 下的脚本。

### DeepSeek Harness（DSH）桌面版 / CLI

已在 DSH `0.4.0-rc.1` Windows 桌面 GUI 真机实测通过（原生 `skill` 工具加载 `save-mode` 并执行 `resume` 成功）。

**推荐做法：本体装一次，项目目录挂入口，不改全局 `cordis.patch.yml`。**
DSH 桌面 GUI 默认扫描项目内的 `.agents/skills` 与 `.dsh/skills`。实测只改 `desktop/cordis.patch.yml` 的 `skill-filesystem.customSkillDirs` 对无头 CLI 有效，但桌面 GUI 的原生 `skill` 工具仍报 `skill "save-mode" is unknown`；把入口放进项目 `.agents/skills/save-mode` 后立即可用。

Windows（在 PowerShell 中执行；Junction 不需要管理员权限）：

```powershell
# 1. 本体安装到稳定目录（含 INSTALL-MANIFEST.json，供更新与安全卸载）
python scripts\install.py --source . --target "$env:USERPROFILE\.claude\skills\save-mode"

# 2. 在你的项目根目录创建入口（指向本体真实目录）
$ws = "D:\path\to\your-workspace"   # 改成你的项目路径
New-Item -ItemType Directory -Force "$ws\.agents\skills" | Out-Null
New-Item -ItemType Junction -Path "$ws\.agents\skills\save-mode" -Target "$env:USERPROFILE\.claude\skills\save-mode"
```

macOS / Linux 用软链接代替 Junction：

```bash
mkdir -p <项目路径>/.agents/skills
ln -s ~/.claude/skills/save-mode <项目路径>/.agents/skills/save-mode
```

也可以不用链接，直接把技能装进项目目录（例如 `python scripts\install.py --source . --target "<项目>\.agents\skills\save-mode"`），每个项目各存一份。

使用注意：
- **开新会话测试**：在 DSH 中新建会话，让 AI「用 skill 工具加载 save-mode，然后读档」。它会返回技能说明并运行 `scripts/save-mode` CLI（读档、记忆、备份都不依赖钩子）。
- **更新只对本体目录**：以后更新仍对本体真实路径跑 `install.py --target <本体目录> --force`（Junction 会自动看到新内容）。**不要把 Junction 路径传给 `install.py` 或 `uninstall.py`**。
- **移除入口用安全命令**：Windows 删 Junction 用 `cmd /c rmdir "<项目>\.agents\skills\save-mode"`（只删链接不删本体；不要用旧版 PowerShell 的 `Remove-Item -Recurse` 删 Junction）；macOS/Linux 用 `unlink <链接路径>`。然后再按需对本体跑 `uninstall`。
- **钩子非必需**：实测不装 DSH 钩子桥接也能完整读档、写记忆和备份。另外 `hooks upgrade` 生成的默认命令是 POSIX 风格（`python3` + `$CLAUDE_PROJECT_DIR`），面向 `.claude/settings*.json`，**不要直接 `--settings` 覆盖 Windows DSH 的 `hooks/settings.windows.json`**（那里通常用 `python.exe` / `python` 与 `${CLAUDE_PROJECT_DIR}`）。
- **想让 DSH 开新会话也自动注入「当前焦点」**：DSH 的 `hooks-claude-code` 桥接只把 JSON `hookSpecificOutput.additionalContext` 注入模型上下文，纯文本 stdout 会被忽略（PreToolUse 退出码 2 拦截不受影响）。把 `session-start-pointer.py` 放到工作区 `hooks/` 后，在 DSH 的 `SessionStart` 钩子命令末尾加上 `--json-context` 即可，例如：

  ```json
  "command": "D:/Python/Python312/python.exe -X utf8 -I \"${CLAUDE_PROJECT_DIR}/hooks/session-start-pointer.py\" --json-context"
  ```

  注意桥接只在 DSH **启动加载配置时**读取一次 `configPath` 文件，修改后需**重启 DSH** 生效；Claude Code 不加这个参数保持默认纯文本即可（两种格式 Claude Code 都支持）。

直接扔给 DSH 里的 AI 安装可用这段话：

> 请把 Save Mode 仓库（或本地仓库目录 `<repo>`）安装为 DSH 技能：先用 `<repo>/scripts/install.py` 把技能本体装到 `%USERPROFILE%\.claude\skills\save-mode`（若已存在则先预览再 `--force` 更新），然后在当前项目创建目录联接 `<项目>\.agents\skills\save-mode` 指向该本体目录，不要修改全局 `cordis.patch.yml`，也不要覆盖 `hooks/settings.windows.json`。装好后运行 `doctor` 验证并告诉我开新会话测试。

已经在用旧存档模式？装上技能后直接一条命令升级，详见 [docs/migration.md](docs/migration.md)：

```bash
python3 -I scripts/save-mode --workspace . hooks status       # 只读检查
python3 -I scripts/save-mode --workspace . hooks upgrade      # 预览（不写文件）
python3 -I scripts/save-mode --workspace . hooks upgrade --yes # 备份并升级工作区钩子
# 随时可原样回滚：hooks rollback --yes
```

不迁移数据库、不删旧文件、不覆盖 `CLAUDE.md` 和记忆，自定义钩子（如 `priv-guard.py`）原样保留。

## 更新现有安装（手动或交给 AI）

更新技能请用安装器，不要手动 `cp` 覆盖（否则哈希清单过期，安全卸载会拒绝）：

```bash
python3 -I scripts/install.py --source <新仓库目录> --target ~/.claude/skills/save-mode --force
python3 -I ~/.claude/skills/save-mode/scripts/save-mode --workspace <工作区> doctor
```

更新器会自动备份旧技能到 `save-mode-install-backups/`、事务替换并重建清单，不覆盖 `CLAUDE.md` 和记忆。工作区钩子如需一并更新，先运行 `save-mode --workspace <工作区> hooks upgrade` 预览，再加 `--yes` 执行（可用 `hooks rollback --yes` 回滚）。

**直接扔给 AI 更新**：把本仓库链接或本地目录发给 AI，附上这句话即可：

> 请按仓库 `SKILL.md` 的「更新现有安装（给 AI 的固定流程）」帮我更新已安装的 Save Mode 技能和当前工作区钩子。必须走 `install.py` 与 `save-mode hooks` 脚本，不要手动 `cp` 覆盖，不要改我的 `CLAUDE.md`、自定义钩子和记忆；完成后跑 `doctor` 和 `selftest.py` 并汇报结果与回滚方法。

## 它解决什么

大模型上下文有限，自动总结有损。Save Mode 把状态外置到文件：

- `assistant/HANDOFF.md`：当前焦点、待办、指针；
- `assistant/SAVE-MODE.md`：轻量流程；
- `memory/`：一文件一事实的长期记忆；
- `backups/`：可恢复的加密备份。

2.0 把状态连续性和交付流程分开：日常聊天不强制读档、写档或全量审计。

## 目录结构

```text
save-mode/
├── SKILL.md
├── VERSION
├── CHANGELOG.md
├── references/
│   ├── workflow.md
│   └── format.md
├── scripts/
│   ├── save-mode-checkpoint.py
│   ├── session-start-pointer.py
│   ├── handoff-store.py
│   ├── save-mode-maintenance.py
│   ├── backup.py
│   ├── restore.py
│   ├── selftest.py
│   └── …
├── templates/
│   ├── CLAUDE.md
│   └── assistant/
│       ├── SAVE-MODE.md
│       ├── HANDOFF.md
│       ├── HANDOFF-archive.md
│       └── persona.md
├── docs/
│   ├── guide.md
│   └── reliability.md
└── hooks/
    └── README.md          # 旧 hooks 目录兼容说明
```

## 无钩子客户端

技能不依赖钩子。任何能读文件或运行命令的客户端都可以：

1. 把 `templates/START-HERE.md` 放进工作区或自定义规则；
2. 使用 `scripts/save-mode` CLI；
3. 不能运行命令时，按 START-HERE 直接读写 Markdown。

自动记忆由客户端规则在重要工作结束时主动执行，不依赖 SessionEnd 钩子。

## 安全卸载

```bash
# 只检查
python3 scripts/save-mode --workspace . uninstall

# 确认删除技能目录
python3 scripts/save-mode --workspace . uninstall --yes
```

默认 dry-run；删除前自动备份；只删技能目录，不碰工作区、记忆、HANDOFF、备份和配置。`__pycache__` 等可再生物不会阻止卸载。若安装时用了 `--apply-workspace`，卸载会恢复安装前的规则文件；安装后用户又改过则默认保留，需 `--force-restore-workspace`。技能文件被修改过时拒绝删除，需 `--force`。可选 `--remove-workspace-hooks` 只删哈希完全匹配的钩子。

## 可选钩子

技能本身不依赖钩子。需要自动焦点摘要、自动备份和会话预览时：

1. 把 `scripts/*.py` 复制到工作区 `hooks/`；
2. 合并 `scripts/settings.example.json` 到工作区设置；
3. 按当前路径改写命令。

脚本只依赖 Python 3.10+ 标准库；安装、卸载和状态写入使用跨平台文件锁，Linux、macOS、Android 与 Windows 均可运行。

## 审计分级

| 级别 | 场景 | 要求 |
|---|---|---|
| L0 | 聊天、讨论 | 不跑测试，不强制存档 |
| L1 | 文档、报告 | 读回检查 |
| L2 | 代码、配置 | 跑相关测试 |
| L3 | 技能、hooks、发布、部署 | 自检 + 记忆巡检 + JSON 校验 + 备份 |

## 维护与备份

```bash
python3 -I scripts/save-mode-maintenance.py --workspace <workspace> --archive
python3 -I scripts/backup.py --workspace <workspace>
python3 -I scripts/restore.py --source <backup-dir> --workspace <new-workspace>
```

备份默认只在本地生成 AES-256 加密 `.7z`，不上传；口令单独保存。包内附带精简技能副本（`skill-bundle/`），恢复后默认落在 `<新工作区>/save-mode-skill/`（可用 `--skill-dir` 指定），新电脑原本没装技能也能直接用包内 CLI 续接。包内 `START-HERE.md` 与 `RESTORE.md` 写明恢复后继续使用存档模式的三种方式（技能 CLI 续接、纯工作区钩子、纯聊天无命令）。

可自定义输出目录：

```bash
python3 -I scripts/save-mode --workspace <workspace> backup \
  --out /path/to/backups --passphrase-dir /path/to/private-passphrases
```

`--out` 与 `--passphrase-dir` 不能放在实际被备份的目录树内（默认口令目录 `assistant/.hooks/full-backup-passphrases/` 会被明确排除，因此允许）。POSIX 下恢复强制文件权限为 `0600`、可执行脚本为 `0700`；Windows 的组/其他权限由 NTFS ACL 决定，脚本仅设置可写/只读属性。目标路径冲突或复制失败会回滚已恢复文件。

## 许可

[MIT](LICENSE)
