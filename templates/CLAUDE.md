# 工作区规则

## 开场
1. 当前请求优先。明确续接或确实缺前情时，才读 `assistant/HANDOFF.md`；收到路径提示不代表要接续上次项目。
2. 需要项目背景时，按本轮任务选择范围，再读命中条目。先看热记忆 `memory/MEMORY.md`；更旧的事实用 `python3 -I hooks/memory-find.py --shared <关键词>` 搜冷索引。

## 记忆
- 热记忆 `memory/MEMORY.md`（建议 ≤3000 字，每会话注入）：只放常驻规则、当前主线、跨任务偏好。
- 冷索引 `memory/MEMORY-INDEX.md`（不自动注入）：保留其余条目。新记忆默认由 `python3 -I hooks/memory-index-sync.py` 追加到冷索引；只有确实每次都要知道的事实才手动加到热记忆。
- 长期记忆只记录确认过的事实（一文件一事实）；只存有出处的事实，一次性请求不写成长期偏好；相关记忆用 `[[name]]` 链接，不复制。
- `pinned: true` 的记忆不参与 stale 提醒，也不自动删除。

## 会话检索（可选）
- 索引：`python3 -I hooks/session-index.py`（默认写到 `assistant/.hooks/sessions.db`，增量；`--rebuild` 重建）。
- 查询：`python3 -I hooks/session-search.py <关键词>`，支持 `--session`、`--role`、`--after/--before`、`--context`、`--json`、`--sessions`、`--prefer-text`。
- 索引只读 jsonl，落库前脱敏；库权限 0600，不放进共享目录、备份或仓库。

## 收尾
- 阶段完成就更新 `assistant/HANDOFF.md`。启用了版本化存档时，先运行 `python3 -I hooks/handoff-store.py read`，用返回的正文和版本号编辑独立草稿，再用 `save --expect <版本> --from <草稿>`。遇到版本冲突先重读合并，不直接覆盖交接条。
- 长期记忆只记录确认过的事实（一文件一事实）；新记忆默认进冷索引，只有确实每次都要知道的才手动加到 `memory/MEMORY.md`。不自动把会话预览转成记忆。
- 只有大事才写 `assistant/journal/YYYY-MM-DD.md`。

## 原则
- 只记结论、决定、下一步，不抄对话原文。
- `HANDOFF.md` 控制在 120 行 / 12,000 字节（约 12KB） 以内；每条主线控制在 1–2 行 / ≤500 字节，细节放报告或记忆并给路径；旧内容移到 `assistant/HANDOFF-archive.md`。
- 人格卡（`assistant/persona.md`）只追加补丁，改正文要先问。
