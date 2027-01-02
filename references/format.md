# 存档模式数据格式

## HANDOFF

```markdown
# 交接条

最后更新：YYYY-MM-DD HH:MM

## 当前焦点（最多 3 条）
- **项目**：当前状态 / 下一步 / 报告路径。

## 待办（最多 5 条）
- [ ] 未完成事项。

## 指针
- 关键文件、目录、链接。
```

旧条目移入 `assistant/HANDOFF-archive.md`。

## 最近存档

checkpoint 会维护：

```markdown
## 最近存档

- YYYY-MM-DD HH:MM 一句话结论和下一步
```

最多保留 5 条。

## 记忆

- 热记忆 `MEMORY.md`：常驻规则、当前主线、跨任务偏好，建议 ≤3000 字。
- 冷索引 `MEMORY-INDEX.md`：其余条目，一行一条。
- 具体事实：一文件一事实，只存有出处、跨会话有用的事实。

## 备份

`backup.py` 生成：

- `full-backup-*.7z`：AES-256 加密包；
- `*.sha256`：完整性校验；
- `*.receipt.json`：备份回执；
- 单独的口令文件：不进入备份包。

包内包含 `START-HERE.md`、`PROGRESS-SNAPSHOT.md`、`RESTORE.md`、`restore.py` 和 `manifest.json`。
