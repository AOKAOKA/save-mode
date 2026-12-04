# 工作区规则

## 开场
1. 当前请求优先。明确续接或确实缺前情时，才读 `assistant/HANDOFF.md`；收到路径提示不代表要接续上次项目。
2. 需要项目背景时，按本轮任务选择范围，再读命中条目。没有分项目索引时，可按需查 `memory/MEMORY.md`。

## 收尾
- 阶段完成就更新 `assistant/HANDOFF.md`。启用了版本化存档时，先运行 `python3 -I hooks/handoff-store.py read`，用返回的正文和版本号编辑独立草稿，再用 `save --expect <版本> --from <草稿>`。遇到版本冲突先重读合并，不直接覆盖交接条。
- 长期记忆只记录确认过的事实（一文件一事实），并在对应索引加一行；不自动把会话预览转成记忆。
- 只有大事才写 `assistant/journal/YYYY-MM-DD.md`。

## 原则
- 只记结论、决定、下一步，不抄对话原文。
- `HANDOFF.md` 控制在 120 行 / 12KB 以内，旧内容移到 `assistant/HANDOFF-archive.md`。
- 人格卡（`assistant/persona.md`）只追加补丁，改正文要先问。
