# 钩子脚本

给 Claude Code 用的可选自动化。Python 3.8+，只用标准库。

## 用法

在项目 `.claude/settings.json` 里配置 `SessionStart` / `SessionEnd`，命令示例见根目录 README。

## 脚本

- `handoff-inject.py --file <HANDOFF.md> [--max-lines 120] [--max-bytes 12000]`：注入交接条，先按行截断再按字节截断，保证输出是合法 UTF-8。
- `memory-index-sync.py [--memory-dir DIR] [--index FILE] [--dry-run]`：扫描记忆 frontmatter，给索引补缺失行；只增不改。
- `memory-lint.py [--memory-dir DIR] [--json] [--strict]`：只读巡检索引与文件的双向一致性、重复、缺字段、超长、过期。
- `protocol-check.py`：Stop 钩子；本会话没 Read/写回交接条时拦截一次，同一会话最多一次。
- `handoff-guard.py`：PostToolUse 钩子；记录交接条每次写入的 sha256/行数/字节数，超过 120 行 / 12KB 时提醒归档。
- `session-start-context.py --data-dir DIR`：有未归档记录时输出一行提示。
- `session-end-capture.py --data-dir DIR`：读取会话记录尾部，提取最后一条用户/助手文本，脱敏后写入 JSONL；异常路径一律 exit 0。
- `session-ack.py --data-dir DIR`：更新 last-seen。
- `selftest.py`：离线验证 `protocol-check` / `memory-lint` / `handoff-guard`，CI 也会跑。

## 注意

- 钩子失败不应阻止会话退出；
- 不修改原始会话记录；
- 先验证钩子真的执行了，再依赖它。
