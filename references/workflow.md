# 存档模式 2.0 运行逻辑

## 原则

文件是状态源，钩子是可选增强，技能负责按需调用。日常聊天不强制读档、写档或全量审计。

## 一次会话

1. SessionStart 可注入最多 3 条当前焦点和 HANDOFF 路径。
2. 模型优先处理当前请求；明确续接时才读完整 HANDOFF。
3. 工作中只保留结论、决定、下一步，不抄对话原文。
4. 重要状态变化时调用 checkpoint，或直接编辑 HANDOFF。
5. SessionEnd 可保存一条脱敏预览，供以后检索。

## 存档入口

- 一键：`scripts/save-mode-checkpoint.py`
- 直接编辑：`scripts/handoff-store.py guard` 自动备份
- 手工：`scripts/handoff-store.py read/save/restore`

## 审计分级

- L0：聊天、讨论，不跑测试。
- L1：文档、报告，读回检查。
- L2：代码、配置，跑相关测试。
- L3：hooks、存档模式、发布、部署，跑自检、记忆巡检、JSON 校验和备份。

## 维护

每周或按需运行 `scripts/save-mode-maintenance.py --archive`。会话索引、快照、预览不是每次收尾必跑项。

## 无钩子回退

客户端不支持钩子时，手动读 HANDOFF、编辑 HANDOFF、运行 checkpoint 即可。核心状态始终是普通 Markdown。

## cccodroid 上得到的可移植性教训

- 钩子不是核心：Claude Code、DSH、Cursor 的钩子能力不同，Windows 还需要 JSON 输出和 apply_patch 适配。
- 绝对路径会失效：脚本必须接受 `--workspace`，不能把手机路径写死。
- 会话数据库是衍生数据：`sessions.db`、快照、预览可丢，HANDOFF 和记忆不能丢。
- 直接编辑不该被硬拦：自动备份比强制手工版本保存更实用。
- 核心状态必须是人能读的 Markdown：换客户端时只需复制文件。
- 备份必须包含凭据和进度，但要加密并分开保存口令。
- 备份目录必须可配置：`--out` 放压缩包，`--passphrase-dir` 放口令；不要把口令写进压缩包或命令行。
- 自动记忆不能依赖 SessionEnd：应由客户端规则或技能在重要工作结束时主动判断。
