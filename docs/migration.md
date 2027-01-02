# 从旧存档模式迁移到 Save Mode 技能

旧存档模式用户**装上技能后可以直接升级**，不需要迁移数据库，也不需要手动复制脚本或手改 JSON。

## 最快路径（30 秒）

```bash
SKILL=/path/to/save-mode-skill

# 1. 体检：检查 Python/7z、安装清单、现有钩子和配置 JSON
python3 -I $SKILL/scripts/save-mode --workspace . doctor

# 2. 只读查看旧钩子差异（不会写文件）
python3 -I $SKILL/scripts/save-mode --workspace . hooks status

# 3. 预览升级计划（仍然不写文件）
python3 -I $SKILL/scripts/save-mode --workspace . hooks upgrade

# 4. 确认后正式升级
python3 -I $SKILL/scripts/save-mode --workspace . hooks upgrade --yes

# 5. 再次体检
python3 -I $SKILL/scripts/save-mode --workspace . doctor
```

## 升级到底做了什么

- **只更新工作区 `hooks/` 里的运行时脚本**（以及它们的本地 import 依赖），不会把 `install.py`、`uninstall.py`、`backup.py` 等技能管理工具塞进 `hooks/`。
- **绝不改动自定义脚本**：像 `priv-guard.py`、`custom.py` 这类非运行时脚本原样保留；settings 里非存档模式的钩子注册（如自定义 PreToolUse Bash 守卫）也完全保留。
- **自动合并 `.claude/settings*.json`**：
  - 把 SessionStart 焦点摘要、Stop 续接提醒、PreToolUse HANDOFF 编辑前备份改成当前规范命令（`$CLAUDE_PROJECT_DIR` 写法，不残留旧工作区绝对路径）；
  - 去掉旧版全文注入 `handoff-inject.py` 和旧预览提醒 `session-start-context.py` 的重复注册（只去掉 settings 注册项，不删磁盘脚本）；
  - 如果原本启用了 `SessionEnd` `session-end-capture.py` 会话预览，默认保留并改写为新路径；也可加 `--with-preview` 显式开启；
  - `permissions` 等非 hooks 字段保持不变。
- **自动留备份与清单**：旧钩子文件、原 settings 和原清单打进 `<workspace>/backups/workspace-hooks/pre-upgrade-<时间戳>.tar.gz`，写入清单 `assistant/.hooks/workspace-hooks.json`。
- **不动** `CLAUDE.md`、`assistant/HANDOFF.md`、记忆文件和会话数据库（因此你原有的个人规则不会被覆盖）。

## 怎么无损回滚

```bash
# 预览
python3 -I $SKILL/scripts/save-mode --workspace . hooks rollback

# 执行（会把最近一次 upgrade 前的脚本和 settings 原样恢复）
python3 -I $SKILL/scripts/save-mode --workspace . hooks rollback --yes
```

- 回滚前还会再给当前状态做一次安全备份。
- 如果升级后你又改过被管理的钩子文件或 settings，默认**拒绝回滚**以免误删你的修改；确认放弃这些修改时才加 `--force`。
- 升级使用事务清单 + 原子复制。若升级过程中进程硬崩溃，`hooks status` 会显示 `interrupted_transaction`；此时直接运行 `hooks rollback --yes` 即可从升级前备份恢复，不需要手动拼文件。

## 工作区规则模板（可选，与钩子升级独立）

钩子升级和规则模板是分开的。如果你也想把 `CLAUDE.md`、`AGENTS.md`、`START-HERE.md` 换成技能模板：

```bash
python3 -I $SKILL/scripts/install.py --source $SKILL --target <已安装技能目录> --workspace . --apply-workspace --force
```

这一步会备份原文件并记录在技能安装清单里，之后卸载技能（`save-mode uninstall --yes`）时按哈希自动恢复。它同样不碰 `assistant/HANDOFF.md` 和记忆。

## 不要同时做

- 不要同时手工保留旧的全文注入和新焦点注入。
- 不要把技能目录放进工作区 `assistant/` 或 `hooks/`。
- 不要删除旧 `HANDOFF-archive.md`、记忆归档或历史备份。

## 旧存档模式跑在 DeepSeek Harness（DSH）里

如果你的旧存档模式在 DSH 工作区里跑（例如钩子目录是 `hooks/`、配置是 `hooks/settings.windows.json`，由 DSH 的 `hooks-claude-code` 桥接加载）：

- **最省事的迁移方式**：装上技能本体，并在项目下建 `<项目>/.agents/skills/save-mode` 入口（Junction/软链接指向本体真实目录）即可。之后的读档、自动记忆、整理、加密备份都走技能 CLI，**不依赖钩子**，原有 `hooks/` 和 `settings.windows.json` 完全不用动。
- **更新钩子脚本但要保留 `settings.windows.json`**：`hooks upgrade` 默认只管理 `.claude/settings.local.json` / `.claude/settings.json`，且生成的规范命令是 POSIX 写法（`python3` + `$CLAUDE_PROJECT_DIR`），与 Windows PowerShell / `pwsh` 下的 `python.exe` + `${CLAUDE_PROJECT_DIR}` 不同。所以在 DSH 工作区**不要直接用 `hooks upgrade` 覆盖 `settings.windows.json`**；保留原配置文件，手动核对替换 `hooks/` 下同名运行时脚本即可。
- 详见 `README.md` 的「DeepSeek Harness（DSH）桌面版 / CLI」小节。
