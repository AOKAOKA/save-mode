# 可选钩子与工具 / Optional hooks and tools

这些脚本使用 Python 3.10+ 标准库。写入状态、存档和备份的命令使用跨平台文件锁（Linux、macOS、Android 与 Windows）；示例命令中的 `python3` 在仅有 `python` 的系统可替换。工具和辅助模块要一起复制；[安装说明](../docs/reliability.md)和[配置示例](settings.example.json)在这里集中维护。

| 工具 | 用途 |
|---|---|
| `session-start-pointer.py` | 注入最多 3 条当前焦点和完整交接条路径；已提示的会话恢复时不重复，压缩后重提 |
| `protocol-check.py` | 有明确续接请求、但未确认读档成功时，在 Stop 提醒一次，不拦截回复 |
| `handoff-store.py` | 读版本、带版本校验保存、查看备份、恢复；`guard` 允许直接编辑，并在编辑前自动快照到 `handoff-store/direct-edit/` |
| `save-mode` | 无钩子 CLI：resume/save/memory/review/doctor/maintain/backup/restore/hooks/uninstall |
| `workspace-hooks.py` | 旧存档模式工作区钩子升级/回滚：默认预览，`--yes` 执行，只复制最小运行时脚本、保留自定义钩子、合并 settings、先备份可原样回滚 |
| `doctor.py` | 只读体检技能清单、Python/7z、HANDOFF、记忆目录、钩子冲突和配置 JSON |
| `install.py` | 安装技能并生成带哈希的 INSTALL-MANIFEST.json |
| `uninstall.py` | 默认 dry-run；--yes 后备份并只删除技能目录，可选精确清理工作区钩子 |
| `save-mode-checkpoint.py` | 一键存档：更新时间、维护最近 5 条摘要并走版本化保存 |
| `memory-write.py` | 写入一条长期事实，检查敏感内容并自动同步索引 |
| `memory-review.py` | 只读汇总结构错误、陈旧条目、长正文和索引缺漏 |
| `backup.py` | 生成 AES-256 加密全量备份、manifest、恢复说明和独立口令文件 |
| `restore.py` | 校验并恢复备份；凭据默认暂存，不覆盖目标 home |
| `memory-find.py` | 按项目或共享索引查关键词（热索引 + 冷索引），默认只返回命中条目的路径；`--body` 在索引命中不足时额外扫描正文（≤256 KB、跳过符号链接与索引文件），输出 `路径:行号: 片段` |
| `memory-lint.py` | 只读巡检热/冷索引；`--strict` 对结构错误失败，启用冷索引后热记忆超过 3000 字算错误；安全扫描默认只提醒；另输出独立的「整理建议」（流水账式「追加」段、超长正文、正文相似度 0.6～0.9 的合并候选对，跳过 `pinned`，不计入错误/警告、不影响 `--strict`，可用 `--advice-append-min`/`--advice-body-chars`/`--advice-dup-low` 调阈值或设 0 关闭；另提示索引描述与 frontmatter 不一致（`--advice-index-drift`，默认 0 关 1 开，人工精简摘要型索引属正常差异默认不提醒），正文扫描上限 1 MB；`--verbose` 或 `--advice` 打印前 15 条，`--json` 的 `advice` 字段含全部） |
| `memory-index-sync.py` | 默认 `--target auto`：有冷索引写冷索引，否则写热索引；`--prune` 清理失效条目，`--refresh` 用 frontmatter 描述覆盖已有条目描述（保留索引中文标题；人工摘要型索引慎用全量，建议配 `--only 文件.md` 定点刷新）并可配 `--dry-run` 预览 |
| `memory-index-trim.py` | 压缩索引里的超长描述（默认找 `<workspace>/memory/` 等记忆目录，支持 `--workspace`/`--memory-dir`/`--index`；只在首段内截断不丢主描述，持锁原子写）；`--dry-run` 预览 |
| `session-index.py` | 增量索引 Claude JSONL 到 `assistant/.hooks/sessions.db`（需 SQLite ≥3.34 的 FTS5 trigram）；inode + 首尾 sha1 指纹识别改写/回滚并重扫，纯追加增量；默认工具输出截断 2048 / 文本 4096 字符，落库前脱敏（含带前缀环境变量键、JWT、PGP 私钥块等）；`--rebuild` 重建，`--prune-missing` 清理已删除会话，`--prune-older-than DAYS` 清理过旧消息，清理后重建 FTS5 + `VACUUM` 回收空间；清理前默认 `VACUUM INTO` 留 `sessions.db.pre-prune.bak` 快照，`--archive-missing` 先把待删行导出到私有 `session-archive/*.jsonl.gz` 并写 `manifest.json`（时间/来源/行数/sha256）；库超过 300 MB 时维护会提醒；缺失的旧会话文件会区分「有快照兜底／无快照」并提示 `--prune-missing` 会删索引记录 |
| `session-search.py` | 查会话索引：关键词、`--session`、`--role`、`--after/--before`、`--context`、`--json`；`--sessions` 列出会话，`--stats` 看索引健康（含归档统计），`--prefer-text` 文本优先，`--any` 任一关键词，`--include-archives`/`--archive-dir` 额外扫描导出的 gzip 归档（命中带 `source_file`），`--only-archives` 只搜归档；短词、1–2 字中文及含标点（如 `deepseek-v4.1`）的词走 LIKE 保证召回，纯文本词走 FTS 且 0 命中不做多余 LIKE 回扫 |
| `session-end-capture.py` | 单独启用的会话尾部预览，有条数、长度和保留期限，可关闭 |
| `session-start-context.py` / `session-ack.py` | 按需查看待阅数量（含最早积压天数）、标记已阅（默认按 `session_id`→`ts` 映射确认，晚结束会话不漏看，兼容旧时间戳）；不注入对话片段 |
| `handoff-archive.py` | 归档带日期的决定/坑与主线（含缩进子行；主线裸 `MM-DD` 需 `--allow-short-date`）；`--max-bytes` 超限强搬兜底（同档主线先搬日期更旧的）；先写归档再存交接条、冲突回滚；拒绝 symlink |
| `handoff-prune.py` | 按 mtime 保留最近 N 个 store 版本命名格式的 `.md`（不动其它文件），持锁删除；`--dry-run` 预览 |
| `save-mode-maintenance.py` | 一条命令检查交接条字节（12,000 B）与行数（120 行）余量（余量 <1,500 B 或单条主线 >1,000 B 提醒）、清理旧版本（默认 50）、记忆 lint、索引同步 dry-run、会话索引（含归档数量/体积统计，超过 200 个或 100 MB 提醒）、会话 jsonl 增量快照（`session-snapshots/`，超过 100 个或 500 MB 提醒，`--skip-session-snapshots` 关闭）、预览与备份年龄（`*.tar.gz`/`*.tgz`）；支持 `--dry-run`、`--archive`（>10,000 B 或 >100 行时自动按 `--max-bytes 9000` 兜底归档，优先搬已完成/旧日期/非主线/大条目）、`--mainline-days`、`--archive-max-bytes`、`--backup`（默认仅本地；加 `--backup-keep N` 透传 `--keep`，加 `--r2-upload`/`--upload-r2` 透传上传，`--no-r2-upload` 显式透传关闭） |
| `handoff-inject.py` | 可选的有界正文导出；使用单行路径时不要同时启用 |

存档模式 2.0 建议每周或需要时运行维护；普通聊天不强制读完整 HANDOFF、不强制写交接条、不强制跑全量审计。会话预览按需查看，不要求每次逐条确认。

`MEMORY.md` 是每会话注入的热记忆（建议 ≤3000 字），`MEMORY-INDEX.md` 是保存其余条目的冷索引；检索默认查两份，新条目默认进冷索引。热记忆只放常驻规则、当前主线、跨任务偏好。

会话索引是可选功能：首次先运行 `session-index.py` 建库，之后维护命令会自动增量更新。索引只读 jsonl，库在私有目录、权限 0600，落库前会脱敏；不要把 `sessions.db` 放进共享目录、备份或仓库。

使用 `python3 -I scripts/selftest.py` 运行离线回归；CI 也会跑这一步。不同宿主的钩子支持有差异，请先开新会话验证配置生效。
