# Changelog

## 1.7.5

- 安全与健壮性加固：
  - `workspace-hooks` 回滚严格校验 manifest 文件名、settings 路径与备份成员，拒绝 `../`、绝对路径和目录外写入/删除；拒绝 `hooks` 根目录及受管文件为符号链接/Junction，强制回滚也不再跟随链接覆盖外部文件。
  - 钩子升级增加事务清单与原子复制：硬崩溃留下 `workspace-hooks-transaction.json`，`hooks status` 会提示，`hooks rollback --yes` 可恢复；冲突检查移入锁内，避免覆盖晚到修改。
  - 安装器递归拒绝来源符号链接，模板从已验证暂存区原子写入；卸载拒绝符号链接 `hooks` 目录。
  - 备份拒绝把输出/口令目录放进被备份树，防止口令入包和递归归档；普通文件使用 `O_NOFOLLOW` + 原子复制，SQLite 先落私有临时文件；轮换同步删除旧口令。
  - 恢复器强化 manifest 类型/权限/路径校验，POSIX 下恢复文件权限收敛为 `0600`（可执行脚本 `0700`），Windows 由 NTFS ACL 决定组/其他权限；目标预检与逐文件回滚避免半恢复；拒绝字符串型 `source_workspace_aliases`。
  - 钩子 stdin 强制 UTF-8，修复 Windows cp1252 下中文路径静默漏备份；`resume` 对坏 UTF-8 HANDOFF 返回友好错误；frontmatter 引号/反斜杠往返、`inf`/`nan` 时间戳、异常 hooks 结构、`passphrase`/`Token` 脱敏均已修复。
  - `save-mode.cmd` 优先验证 `py -3`，失败回退验证 `python >= 3.10`，避免 Windows Store 别名或旧 Python 抢占。
- 自检扩展到 **104 项**，新增符号链接、路径穿越、崩溃事务、cp1252 stdin、备份递归/轮换、恢复权限/事务等回归用例；本机 Linux、C locale 与笔记本原生 Windows 均全量通过（Windows 跳过 2 项 POSIX 用例）。

## 1.7.4

- 自检扩展至 85 项（新增 `--json-context` 用例与 3 组真实多进程并发用例；Linux 跳过 1 项 POSIX 权限用例、Windows 跳过 2 项 POSIX 用例），本地与 CI 全量运行。
- 多会话并发竞态修复（全部在隔离临时工作区用真实多进程并发压测验证，自检新增 3 组并发用例）：
  - `save-mode-checkpoint.py` 原先所有并发进程共用固定草稿文件 `checkpoint-draft.md`，互相覆盖或读到半截草稿；现改为每进程独立临时草稿（原子写入、`0600`、`finally` 清理），并对 `handoff-store` 的 revision 冲突（退出码 3）与锁忙（`Save Mode lock busy`）做有限次数指数退避重试（最多 12 次，每次重读最新 HANDOFF 后合并摘要再提交），多会话同时「存档」不再丢摘要或误报失败。
  - `memory-write.py` 原先非原子写文件且无写锁，回滚可能覆盖并发写入；现增加记忆目录级写锁 `.memory-write.lock`（超时 20s，锁顺序固定为 `.memory-write.lock` → `.memory-index.lock`），配合原子 `replace_bytes` 写入与原子回滚，并把 `target.exists()` 检查放进锁内消除 TOCTOU（并发不带 `--force` 写同名记忆只有 1 个成功）。同步索引时传 `--refresh --only <当前文件名>`，使覆盖更新描述后索引行同步刷新且不触碰其他索引行。
  - `memory-index-sync.py` 原先在锁外判断 `creating = not index.is_file()`，并发首次建索引时后进锁进程用表头覆盖前一进程已创建的索引导致丢条目；现把 `creating` 判断与读取移进 `.memory-index.lock`（超时 15s）内。
- `session-start-pointer.py` 新增可选参数 `--json-context`：输出标准 `{"hookSpecificOutput":{"hookEventName":"SessionStart","additionalContext":...}}` JSON。解决 DeepSeek Harness（DSH）的 `hooks-claude-code` 桥接只注入 JSON `additionalContext`、忽略纯文本 stdout 导致 SessionStart 焦点静默不注入的问题（默认纯文本输出完全不变，Claude Code 不受影响）。DSH 在 SessionStart 命令末尾加 `--json-context` 并重启 DSH 即可自动注入焦点。
- 文档补充 DeepSeek Harness（DSH）安装与迁移实测说明：DSH 0.4.0 Windows 桌面 GUI 实测验证项目级 `.agents/skills/save-mode`（Junction/软链接指向本体）可被原生 `skill` 工具加载并执行 `resume`，而仅改全局 `cordis.patch.yml` 的 `customSkillDirs` 在 GUI 中报 `unknown`；写明更新/卸载不要传链接路径、移除 Junction 的安全命令，以及不要把 POSIX 风格的 `hooks upgrade` 输出直接覆盖 Windows DSH 的 `hooks/settings.windows.json`。

## 1.7.3

- Windows 真机自检修复：跨平台锁在 Windows 下不再写入被锁的第 0 字节（`os.write` 会触发 `PermissionError` 导致锁失效），改用纯 `lseek(0)` + `msvcrt.locking` 并加 `O_BINARY`。
- 其余中文输出脚本（会话索引/搜索、handoff-archive/prune、会话预览等）统一配置 UTF-8 stdio。
- 自检在原生 Windows 可完整运行：`run_script` 加 `errors="replace"` 避免 Windows `stderr=None` 断言崩溃；权限位断言仅限 POSIX；POSIX `sh` 命令测试在非 POSIX 跳过或用 Python 直跑替代；假 7z 在 Windows 用 `.bat` 包装。
- 修复 `session-start-context.py` 在 Windows 用 `select` 读 stdin 管道失败导致无法排除当前会话的问题（Windows 直接读二进制 UTF-8 stdin）；`backup.py` 使用 `which` 找到的 7z 路径并正确转义 `.bat` 空格路径。
- 修复 `save-mode memory` / `review` 未透传 `--memory-dir`（`memory` 同时补 `--force`）的问题——该问题在 DSH 电脑端到端实测中由真实 AI 模型暴露。
- GitHub CI 的 Windows 任务加入完整 `selftest.py`（共 81 项；Windows 上跳过 2 项 POSIX 专属用例）。

## 1.7.2

- 新增 `save-mode hooks status / upgrade / rollback`：旧存档模式用户装上技能后可直接一键升级工作区钩子，无需手动复制脚本或手改配置。
- `hooks upgrade` 默认只预览，`--yes` 才执行；只复制运行时脚本（不搬安装/卸载/备份工具进 `hooks/`），保留自定义钩子（如 `priv-guard.py`）与 `SessionEnd` 预览，清理旧 `handoff-inject.py` / `session-start-context.py` 注册并改写旧路径为 `$CLAUDE_PROJECT_DIR`。
- 升级前自动备份旧钩子与 settings，`hooks rollback --yes` 原样恢复；升级后二次修改过的文件默认拒绝回滚（可用 `--force`）。
- `doctor` 在工作区有钩子脚本时提示 `hooks upgrade` 命令。
- 备份内新增 `skill-bundle/` 精简技能副本（快速/全量均带）；`restore.py` 默认恢复到 `<workspace>/save-mode-skill/`（支持 `--skill-dir`），新电脑不预先装技能也能立即用包内 CLI 续接。
- 备份包内 `START-HERE.md` 与 `RESTORE.md` 新增“恢复后如何继续使用存档模式”，写明技能续接、纯工作区钩子、纯聊天无命令三种方式。
- `SKILL.md` 与中英 README 新增「更新现有安装（给 AI 的固定流程）」：明确必须走 `install.py --force`（禁止手动 `cp` 导致清单失效），不覆盖用户 `CLAUDE.md`/记忆，并提供可直接发给 AI 的更新话术。
- CI 实测修复：跨平台锁目录在 `umask 0022` 下中间层目录变为 `0755` 的问题（改为逐级 `0700` 创建）；Windows 原生 `python -I` 忽略 `PYTHONIOENCODING` 导致中文输出 `cp1252` 崩溃的问题（各脚本显式 `reconfigure` UTF-8）；`replace_bytes` 在文件句柄未关闭时 `os.replace` 导致 Windows `WinError 32` 的问题（先关闭句柄再原子替换，并加 AST 静态检查防回归）；Windows 下执行 `uninstall --yes` 删除自身 `.cmd` 所在目录导致 cmd.exe 回读失败的问题（`python ... %* & exit` 同行退出进程并继承 `ERRORLEVEL`，不开延迟扩展以保留参数中的 `!`）。
- Windows `fstat`/`lstat` inode 差异导致 HANDOFF 误判「读取期间被改动」的问题（Windows 下改用大小 + mtime_ns 判断）；`backup.py` 与维护脚本子进程显式指定 UTF-8 解码；增加跨平台 AST 静态检查。
- 并入 `priv-guard.py` 可选回归测试；自检扩展到 79 项（无 `priv-guard` 环境 1 项跳过；自检默认以 `umask 0022` 运行）。

## 1.7.1

- 安装器拒绝来源与目标互相包含，改为暂存后切换，工作区应用失败可回滚。
- 恢复器严格按 manifest 白名单复制，拒绝额外文件和目标符号链接。
- 备份记忆目录支持含空格/下划线的 canonical slug；显式 `--home` 不再回退真实用户目录。
- 备份 CLI 新增 `--out` 与 `--passphrase-dir` 自定义路径。
- 修复空记忆目录首次写入、嵌套 `metadata.pinned`、AWS 密钥脱敏、`memory-find --body` 脱敏和 ccc `last-prompt` 续接。
- 安装、卸载和状态写入统一跨平台锁；卸载先预检工作区恢复，失败时回滚。
- 备份轮转始终保护本次新包；不在进程参数中放置备份口令。
- 自检扩展到 69 项，新增真实 7z 往返和对抗用例；CI 增加 Windows 原生冒烟。

## 1.7.0

- 将存档模式改造为可安装的 Save Mode 技能。
- 新增无钩子 CLI：`resume`、`save`、`memory`、`review`、`doctor`、`maintain`、`backup`、`restore`、`uninstall`。
- 新增自动记忆写入、敏感信息拦截、记忆整理和多记忆目录识别。
- 新增快速备份、全量加密备份、备份轮转和恢复校验。
- 新增安全安装/卸载：哈希清单、dry-run、删除前备份、符号链接与路径越界防护、工作区模板恢复。
- 新增跨平台安装锁和 Windows `save-mode.cmd` 包装。
- 新增旧存档模式迁移指南和客户端无关的 `START-HERE.md` / `AGENTS.md` 模板。
- 自检扩展到 54 项。
