---
name: save-mode
description: 自动记忆、记忆管理、跨会话续接、旧存档模式一键升级和加密备份恢复。用户说「记住」「记忆」「整理记忆」「存档」「读档」「继续上次」「备份」「升级存档模式」「更新技能」「更新存档模式」或提到 Save Mode 时使用；不依赖钩子，任何能读文件或运行命令的客户端都可使用。
---

# Save Mode · 记忆管家

把长期事实、当前焦点和备份放在普通 Markdown 文件里。钩子可选，CLI 和客户端规则是主要入口。

## 何时使用

- 用户说「记住」「这个以后要知道」「整理记忆」；
- 用户说「存档」「读档」「继续上次」；
- 用户要求备份、恢复或维护存档模式；
- 重要工作结束，模型应主动判断是否有值得保存的长期事实。

普通聊天不需要主动调用。

## 路径

- 技能根目录：本 `SKILL.md` 所在目录。
- 工作区：当前项目根目录。
- 交接条：`<workspace>/assistant/HANDOFF.md`
- 记忆：`<workspace>/memory/` 或客户端默认记忆目录。
- 无钩子 CLI：`<skill-root>/scripts/save-mode`

## 自动记忆规则

每次重要工作结束前，主动判断是否有跨会话有用、有出处的事实：

- 有 → 写入记忆，不等用户说「记住」；
- 没有 → 不写，避免噪声。

禁止写入：API Key、口令、私钥、令牌、一次性请求、未解决失败、猜测和对话原文。

能运行命令时：

```bash
python3 <skill-root>/scripts/save-mode --workspace <workspace> memory \
  --name short-slug --description 一句话摘要 --type project --body 事实正文
# 可选：--memory-dir <目录> 指定写入的记忆目录；已存在同名记忆时加 --force 覆盖
```

不能运行命令时，按现有记忆格式直接写 Markdown，并更新索引。

## 更新现有安装（给 AI 的固定流程）

用户说「更新技能」「更新存档模式」「拉最新仓库帮我升级」时，按以下顺序执行；**严禁直接用 `cp` 覆盖已安装技能目录**（否则 `INSTALL-MANIFEST.json` 哈希过期，体检报错且安全卸载被拒）：

1. **确认新来源**：用户给的本地目录或刚 `git clone` 的临时目录，记为 `<new-source>`；确认其中有 `SKILL.md` 和 `VERSION`。
2. **确认目标目录**：已安装技能目录 `<target>`（默认 `~/.claude/skills/save-mode`，目录名必须是 `save-mode`）。若技能是通过符号链接或 Windows Junction（例如 `<项目>/.agents/skills/save-mode`）引入的，**必须先把 `<target>` 解析为链接指向的本体真实目录**，不要对链接路径直接运行安装器。先用旧技能跑体检留档：
   `python3 -I <target>/scripts/doctor.py --workspace <工作区>`（工作区不存在时也可省略 `--workspace` 或传当前项目目录）。
3. **更新技能本体**（从 `<new-source>` 调用脚本，不要从正在被覆盖的旧目录里运行；不要加 `--apply-workspace`）：
   ```bash
   python3 -I <new-source>/scripts/install.py --source <new-source> --target <target> --force
   ```
   安装器会自动备份旧技能到同级 `save-mode-install-backups/`、事务替换并重写哈希清单；失败会自动回滚。此步骤**不修改用户的 `CLAUDE.md`、`HANDOFF.md`、自定义钩子或记忆**。
4. **验证新技能**（直接运行 `<target>` 里的副本）：
   ```bash
   python3 -I <target>/scripts/save-mode --workspace <工作区> doctor
   python3 -I <target>/scripts/selftest.py
   ```
5. **按需更新工作区钩子**（先预览给用户看，得到同意再加 `--yes`）：
   ```bash
   python3 -I <target>/scripts/save-mode --workspace <工作区> hooks status
   python3 -I <target>/scripts/save-mode --workspace <工作区> hooks upgrade          # 预览
   python3 -I <target>/scripts/save-mode --workspace <工作区> hooks upgrade --yes     # 用户同意后
   ```
   回滚工作区钩子用 `save-mode --workspace <工作区> hooks rollback --yes`；回滚技能本体则解压第 3 步的 `save-mode-install-backups/*.tar.gz`。
6. **如实汇报**：给出 `VERSION`、doctor/自检/钩子状态、备份路径与回滚方法；失败或跳过的项目单独列出。

## 常用命令

### 续接

```bash
python3 <skill-root>/scripts/save-mode --workspace <workspace> resume
```

### 存档

```bash
python3 <skill-root>/scripts/save-mode --workspace <workspace> save "一句话结论和下一步"
```

### 整理记忆

```bash
python3 <skill-root>/scripts/save-mode --workspace <workspace> review
python3 <skill-root>/scripts/save-mode --workspace <workspace> maintain
```

`review` 只读检查结构错误、陈旧条目、长正文和索引缺漏；`maintain` 归档旧交接条并做常规巡检。

### 体检

```bash
python3 <skill-root>/scripts/save-mode --workspace <workspace> doctor
```

只读检查技能清单、Python/7z、HANDOFF、记忆目录、钩子冲突和配置 JSON。安装后、卸载前建议各跑一次。

```bash
python3 <skill-root>/scripts/save-mode --workspace <workspace> backup --quick
```

只备份规则、HANDOFF、记忆和必要凭据，排除会话索引、快照和大归档。

### 全量备份

```bash
python3 <skill-root>/scripts/save-mode --workspace <workspace> backup
```

自定义压缩包目录和口令目录：

```bash
python3 <skill-root>/scripts/save-mode --workspace <workspace> backup \
  --out /path/to/backups --passphrase-dir /path/to/private-passphrases
```

`--out` 只影响压缩包、校验文件和回执；口令始终单独保存，不会放进压缩包。输出/口令目录不能位于实际被备份树内（默认口令目录被明确排除，允许）。

### 恢复

```bash
python3 <skill-root>/scripts/save-mode --workspace <new-workspace> restore --source <备份解压目录>
```

凭据默认暂存到 `restored-environment/`，不覆盖目标 home。备份内附带精简技能副本（`skill-bundle/`），恢复后默认放在 `<new-workspace>/save-mode-skill/`，即使新电脑原本没装技能，也可以直接运行它的 CLI 继续存档模式。恢复包内的 `START-HERE.md` 和 `RESTORE.md` 写明三种继续使用方式（包内技能续接、纯工作区钩子、纯聊天无命令）。

### 旧存档模式一键升级工作区钩子

已经装了技能，但工作区还跑着旧存档模式钩子时：

```bash
# 只读检查差异、旧路径注册和会保留的自定义脚本
python3 <skill-root>/scripts/save-mode --workspace <workspace> hooks status
# 默认只预览
python3 <skill-root>/scripts/save-mode --workspace <workspace> hooks upgrade
# 备份旧钩子与 settings 后执行升级
python3 <skill-root>/scripts/save-mode --workspace <workspace> hooks upgrade --yes
# 需要时原样回滚到最近一次升级前（同样先预览、回滚前再备份）
python3 <skill-root>/scripts/save-mode --workspace <workspace> hooks rollback --yes
```

升级只动工作区 `hooks/` 里的运行时脚本和存档模式钩子注册，不碰 `priv-guard.py` 等自定义脚本，不覆盖 `CLAUDE.md`、`HANDOFF.md` 和记忆。若升级后改过被管理的文件，回滚默认拒绝执行，需显式 `--force`。升级过程有事务清单；若进程硬崩溃，`hooks status` 会提示未完成事务，执行 `hooks rollback --yes` 即可恢复。详见 `<skill-root>/docs/migration.md`。

## 无钩子客户端

- 把 `<skill-root>/templates/START-HERE.md` 放进工作区或自定义规则；
- 或把 `templates/AGENTS.md` 放进项目根目录；
- 不能运行命令的客户端可按文本规则直接读写 Markdown。

### DeepSeek Harness（DSH）客户端

- **桌面 GUI 原生 `skill` 工具找不到技能时**：优先把技能本体链接（或安装）到 `<workspace>/.agents/skills/save-mode`（或 `.dsh/skills/save-mode`），开新会话验证。实测 DSH 0.4.0 Windows 桌面 GUI 只改全局 `cordis.patch.yml` 的 `customSkillDirs` 仍可能报 `skill "save-mode" is unknown`，而项目 `.agents/skills/save-mode` 入口能立即被识别（Junction/软链接可用，创建方法与卸载注意见 `README.md` 的 DeepSeek Harness 小节）。
- **不要对链接路径跑安装/卸载**：`<skill-root>` 若经由 Junction/软链接进入（路径里含 `.agents/skills`），先解析到本体真实目录，再对本体的真实路径执行 `install.py --target` 或 `uninstall`；移除链接本身用 `cmd /c rmdir`（Windows Junction）或 `unlink`（POSIX），不用 `Remove-Item -Recurse` 删 Windows Junction。
- **钩子非必需**：DSH 下直接用 CLI 完成读档、记忆、备份即可；`hooks upgrade` 默认写的是 POSIX 命令到 `.claude/settings*.json`，不要直接覆盖 Windows DSH 自有的 `hooks/settings.windows.json`。
- **DSH 上要 SessionStart 自动焦点**：DSH 的 `hooks-claude-code` 桥接只注入 JSON `hookSpecificOutput.additionalContext`（纯文本 stdout 会丢弃），给 `session-start-pointer.py` 的钩子命令加 `--json-context` 并重启 DSH 生效；Claude Code 不需要加。

## 安全卸载

默认只检查，不删除：

```bash
python3 <skill-root>/scripts/save-mode --workspace <workspace> uninstall
```

确认后实际卸载：

```bash
python3 <skill-root>/scripts/save-mode --workspace <workspace> uninstall --yes
```

卸载器只删除技能目录，删除前自动备份；工作区、记忆、HANDOFF、备份和配置不会被修改。如果安装时使用了 `--apply-workspace`，卸载会自动恢复安装前的规则文件；安装后你又改过这些文件时，默认保留，需 `--force-restore-workspace` 才覆盖。`__pycache__` 等可再生物不会阻止卸载。技能文件被改过时拒绝删除，需显式 `--force`。`--remove-workspace-hooks` 只清理与技能清单哈希完全一致的工作区钩子。

## 可选钩子

只有需要自动焦点摘要、编辑前自动备份和续接提醒时才安装。推荐直接用 CLI（自动备份、合并配置、可回滚）：

```bash
python3 <skill-root>/scripts/save-mode --workspace <workspace> hooks upgrade --yes
```

手动方式（仅限特殊环境）：按 `<skill-root>/scripts/settings.example.json` 里的钩子脚本和它们的 import 依赖放入工作区 `hooks/`，不要一次把整个 `scripts/` 目录复制进 `hooks/`；一般优先用 `hooks upgrade`。

## 安全

- 不读取、打印或转述密钥内容。
- 备份、恢复、覆盖配置前先说明范围并征得同意。
- 失败、跳过、部分完成单独汇报；没有证据就写「未验证」。
- 同一问题重试超过 2 次就停下报告卡点。

## 参考

- `<skill-root>/references/workflow.md`
- `<skill-root>/references/format.md`
- `<skill-root>/templates/START-HERE.md`
