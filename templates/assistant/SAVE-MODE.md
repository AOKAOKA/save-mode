# 存档模式 2.0 · 轻量流程

目标：保留跨会话续接能力，去掉每次聊天都按项目交付运行的仪式感。

## 开场

- SessionStart 注入最多 3 条当前焦点和 HANDOFF 路径。
- 普通聊天不需要读完整 HANDOFF。
- 只有明确续接某个项目或任务需要前情时，才读取对应条目和报告。

## 存档

重要状态变化时，优先使用 save-mode 技能：

```bash
python3 <skill-root>/scripts/save-mode --workspace . save "一句话结论和下一步"
```

未安装技能但已安装钩子时：

```bash
python3 -I hooks/save-mode-checkpoint.py --summary "一句话结论和下一步"
```

或直接编辑 `assistant/HANDOFF.md`。启用钩子时，编辑前会自动留快照。

HANDOFF 只保留当前焦点（最多 3 条）、待办（最多 5 条）和指针；旧条目移入 `assistant/HANDOFF-archive.md`。

## 审计分级

| 级别 | 场景 | 要求 |
|---|---|---|
| L0 | 聊天、方案讨论 | 不跑测试，不强制写 HANDOFF |
| L1 | 文档、报告 | 读回检查路径、结论、链接 |
| L2 | 代码、配置 | 跑相关测试 |
| L3 | hooks、存档模式、发布、部署 | `selftest.py` + `memory-lint.py --strict` + 配置 JSON 校验 + 备份 |

## 维护

- 每次存档：只更新 HANDOFF，必要时归档。
- 每周或需要时：运行 `python3 <skill-root>/scripts/save-mode --workspace . maintain`；未安装技能时使用 `python3 -I hooks/save-mode-maintenance.py --archive`。
- 会话索引、快照、预览不属于每次收尾必跑项。

## 记忆与预览

- 只写跨会话有用、有出处的事实。
- 会话预览按需查看，不要求每次逐条确认。

## 回滚

启用钩子前先备份 `CLAUDE.md`、`assistant/HANDOFF.md`、`hooks/` 和设置文件。需要回滚时恢复该快照即可。
