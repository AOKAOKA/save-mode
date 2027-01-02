# Save Mode · 给任意客户端的引导

如果你是新设备或新客户端里的 AI，请按以下规则工作。无需钩子，只需能读文件；能运行命令时功能更完整。

## 开场

- 先读 `assistant/HANDOFF.md` 的“当前焦点”。
- 当前用户请求优先；只有明确续接或需要前情时，才读完整交接条和报告。

## 自动记忆

每次重要工作结束前，自动判断：

1. 是否产生了跨会话有用且有出处的事实？
2. 是否改变了长期规则、项目状态或用户偏好？
3. 是否值得下次开会话时知道？

如果答案是“是”，主动写入记忆，不需要用户说“记住”。不要写：

- API Key、口令、私钥、令牌；
- 一次性请求；
- 未解决的失败或猜测；
- 对话原文。

能运行命令时：

```bash
python3 <skill-root>/scripts/save-mode --workspace . memory \
  --name short-slug \
  --description 一句话摘要 \
  --type project \
  --body 事实正文
```

不能运行命令时，按 `memory/` 现有格式直接写 Markdown，并更新索引。

## 存档

重要进度变化时：

```bash
python3 <skill-root>/scripts/save-mode --workspace . save "一句话结论和下一步"
```

不能运行命令时，直接更新 `assistant/HANDOFF.md`。

## 整理与备份

```bash
python3 <skill-root>/scripts/save-mode --workspace . review
python3 <skill-root>/scripts/save-mode --workspace . maintain
python3 <skill-root>/scripts/save-mode --workspace . backup --quick
python3 <skill-root>/scripts/save-mode --workspace . backup
python3 <skill-root>/scripts/save-mode --workspace . backup \
  --out /path/to/backups --passphrase-dir /path/to/private-passphrases
```

`--out` 放压缩包、校验文件和回执；`--passphrase-dir` 单独放口令。口令不要和压缩包一起上传到公共网盘。

恢复：

```bash
python3 <skill-root>/scripts/save-mode --workspace /new/workspace restore --source /path/to/extracted-backup
```

### 交给 AI 或自助重建

加密包解开后自带 `START-HERE.md`、`PROGRESS-SNAPSHOT.md`、`RESTORE.md`、`manifest.json` 和恢复脚本。新 AI 先读 `START-HERE.md`，再运行：

```bash
python3 -I restore.py --workspace /new/workspace
```

只给 `.7z` 不够，还必须单独提供口令；含凭据的全量包只适合本机 AI 或可信环境。恢复脚本会校验所有文件，凭据默认暂存到 `restored-environment/`，不覆盖新设备配置。包内若带 `skill-bundle/`，恢复后会在 `<新工作区>/save-mode-skill/` 有一份完整技能副本可直接运行 `save-mode` CLI；包内 `START-HERE.md` 和 `RESTORE.md` 写明三种继续使用方式。

## 旧存档模式一键升级钩子

工作区还装着旧存档模式钩子、但已装上本技能时：

```bash
python3 <skill-root>/scripts/save-mode --workspace . hooks status
python3 <skill-root>/scripts/save-mode --workspace . hooks upgrade        # 只预览
python3 <skill-root>/scripts/save-mode --workspace . hooks upgrade --yes   # 备份后执行
python3 <skill-root>/scripts/save-mode --workspace . hooks rollback --yes  # 原样回滚
```

## 卸载技能

```bash
python3 <skill-root>/scripts/save-mode --workspace . uninstall
python3 <skill-root>/scripts/save-mode --workspace . uninstall --yes
```

默认只检查；实际卸载前会备份，只删除技能目录，不删除工作区、记忆、HANDOFF、备份或配置。若安装时使用了 `--apply-workspace`，卸载会恢复安装前的规则文件；安装后用户又改过则默认保留，需 `--force-restore-workspace`。技能文件被修改过时需要 `--force`。

## 客户端差异

- Claude Code：可使用 `CLAUDE.md`、技能和可选钩子。
- Cursor / Codex / 其他：把本文件内容放进自定义规则或项目说明。
- 纯聊天客户端：上传本文件和 HANDOFF，按文本规则执行。

核心状态始终是普通 Markdown；脚本只是可选的加速器。
