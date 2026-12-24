# 可选钩子与工具 / Optional hooks and tools

这些脚本使用 Python 3.10+ 标准库。写入状态、存档和备份的命令需要 POSIX 文件锁（例如 Linux、macOS、Android 或 WSL）。工具和辅助模块要一起复制；[安装说明](../docs/reliability.md)和[配置示例](settings.example.json)在这里集中维护。

| 工具 | 用途 |
|---|---|
| `session-start-pointer.py` | 只提示一行交接条路径，已提示的会话恢复时不重复，压缩后重提 |
| `protocol-check.py` | 有明确续接请求、但未确认读档成功时，在 Stop 提醒一次，不拦截回复 |
| `handoff-store.py` | 读版本、带版本校验保存、查看备份、恢复；`guard` 拒绝编辑工具直接写交接条 |
| `memory-find.py` | 按项目或共享索引查关键词（热索引 + 冷索引），只返回命中条目的路径 |
| `memory-lint.py` | 只读巡检热/冷索引；`--strict` 对结构错误失败，启用冷索引后热记忆超过 3000 字算错误；安全扫描默认只提醒；另输出独立的「整理建议」（流水账式「追加」段、超长正文、正文相似度 0.6～0.9 的合并候选对，跳过 `pinned`，不计入错误/警告、不影响 `--strict`，可用 `--advice-append-min`/`--advice-body-chars`/`--advice-dup-low` 调阈值或设 0 关闭；`--verbose` 或 `--advice` 打印前 15 条，`--json` 的 `advice` 字段含全部） |
| `memory-index-sync.py` | 默认 `--target auto`：有冷索引写冷索引，否则写热索引；`--prune` 清理失效条目，`--dry-run` 只预览 |
| `memory-index-trim.py` | 压缩冷索引里的超长描述；`--dry-run` 预览 |
| `session-index.py` | 增量索引 Claude JSONL 到 `assistant/.hooks/sessions.db`（FTS5 trigram）；默认工具输出截断 2048 / 文本 4096 字符，落库前脱敏；`--rebuild` 重建，`--prune-missing` 清理已删除会话；库超过 300 MB 时维护会提醒 |
| `session-search.py` | 查会话索引：关键词、`--session`、`--role`、`--after/--before`、`--context`、`--json`；`--sessions` 列出会话，`--stats` 看索引健康，`--prefer-text` 文本优先，`--any` 任一关键词；短词与 2 字中文自动 LIKE |
| `session-end-capture.py` | 单独启用的会话尾部预览，有条数、长度和保留期限，可关闭 |
| `session-start-context.py` / `session-ack.py` | 按需查看待阅数量、标记已阅；不注入对话片段 |
| `handoff-inject.py` | 可选的有界正文导出；使用单行路径时不要同时启用 |

`MEMORY.md` 是每会话注入的热记忆（建议 ≤3000 字），`MEMORY-INDEX.md` 是保存其余条目的冷索引；检索默认查两份，新条目默认进冷索引。热记忆只放常驻规则、当前主线、跨任务偏好。

会话索引是可选功能：首次先运行 `session-index.py` 建库，之后维护命令会自动增量更新。索引只读 jsonl，库在私有目录、权限 0600，落库前会脱敏；不要把 `sessions.db` 放进共享目录、备份或仓库。

使用 `python3 -I hooks/selftest.py` 运行离线回归；CI 也会跑这一步。不同宿主的钩子支持有差异，请先开新会话验证配置生效。
