# 可选钩子与工具 / Optional hooks and tools

这些脚本使用 Python 3.10+ 标准库。写入状态、存档和备份的命令需要 POSIX 文件锁（例如 Linux、macOS、Android 或 WSL）。工具和辅助模块要一起复制；[安装说明](../docs/reliability.md)和[配置示例](settings.example.json)在这里集中维护。

| 工具 | 用途 |
|---|---|
| `session-start-pointer.py` | 只提示一行交接条路径，已提示的会话恢复时不重复，压缩后重提 |
| `protocol-check.py` | 有明确续接请求、但未确认读档成功时，在 Stop 提醒一次，不拦截回复 |
| `handoff-store.py` | 读版本、带版本校验保存、查看备份、恢复；`guard` 拒绝编辑工具直接写交接条 |
| `memory-find.py` | 按项目或共享索引查关键词，只返回命中条目的路径 |
| `memory-lint.py` | 只读巡检；`--strict` 对结构错误失败，超长或陈旧只提醒 |
| `memory-index-sync.py` | 手动补索引，保留现有内容；`--dry-run` 只预览 |
| `session-end-capture.py` | 单独启用的会话尾部预览，有条数、长度和保留期限，可关闭 |
| `session-start-context.py` / `session-ack.py` | 按需查看待阅数量、标记已阅；不注入对话片段 |
| `handoff-inject.py` | 可选的有界正文导出；使用单行路径时不要同时启用 |

使用 `python3 -I hooks/selftest.py` 运行离线回归。这不是现有 CI 的一部分。不同宿主的钩子支持有差异，请先开新会话验证配置生效。
