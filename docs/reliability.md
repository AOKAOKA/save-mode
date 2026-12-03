# 可靠性增强：从 7 到 8.5

> 存档模式的核心理念不变：会话是草稿纸，工作区是存档点。
> 这份文档补的是「钩子能跑之后，怎么让协议真的被执行、记忆库不腐化、交接条不悄悄超限」。

## 为什么原来只有 7 分

按「单机、单人、当前规模」评估，原来的 7 分主要扣在四处：

| 问题 | 表现 |
|---|---|
| 协议无强制力 | 规则写了「开场读交接条、阶段完成写回」，但模型漏做不会报错 |
| 记忆库只看「有没有」 | 索引同步只补缺失；重复、缺字段、超长、过期不管 |
| 交接条写入无记录 | 没有版本、没有并发提示；超限只能靠人看 |
| 只有冒烟测试 | CI 只做 `py_compile` 和一次注入，钩子是否真的执行没有回归 |

## 新增的三个钩子

### 1. `protocol-check.py`（Stop）

本会话结束时检查：有没有 `Read` 过 HANDOFF，或 `Write` / `Edit` 过 HANDOFF。

- 有：放行，写一条 `ok` 日志；
- 没有：第一次 Stop 拦截一次，提示先读交接条；
- 同一会话最多拦截一次，避免循环；
- `compact` 后由 `SessionStart` 清掉本会话的协议标记，下一次 Stop 重新检查。

只识别 Read / Write / Edit / MultiEdit / NotebookEdit；用 Bash 的 `cat` / `sed` 读写不会被识别。这是有意的：钩子只做兜底，不替代规则。

### 2. `memory-lint.py`（手动或 SessionStart）

只读巡检，检查：

- 索引指向不存在的文件；
- 记忆文件没有进索引；
- 索引重复链接；
- frontmatter 缺 `name` 或 `description`；
- 索引行超过 `--max-line-chars`（默认 200）；
- 索引超过 `--max-index-lines`（默认 200 行）；
- 文件超过 `--stale-days`（默认 180 天）未更新（警告，不算错误）。

默认输出一行摘要；`--json` 输出明细；`--strict` 在 CI 里发现问题返回 1。

### 3. `handoff-guard.py`（PostToolUse）

交接条每次被 `Write` / `Edit` / `MultiEdit` 后：

- 记录 `sha256`、行数、字节数、会话 id 到 `assistant/.hooks/handoff-history.jsonl`；
- 超过 120 行 / 12KB 时输出 `systemMessage`，提醒把旧内容移到 `HANDOFF-archive.md`。

它不做强锁，但留下了可追溯的版本记录；并发写入至少能被发现。

## 接入

```json
{
  "hooks": {
    "SessionStart": [
      {
        "hooks": [
          {
            "type": "command",
            "command": "python3 -I ./hooks/memory-index-sync.py; python3 -I ./hooks/memory-lint.py; f=./assistant/HANDOFF.md; [ -f \"$f\" ] && { echo '## 上次交接'; echo; python3 -I ./hooks/handoff-inject.py --file \"$f\"; }",
            "timeout": 10
          }
        ]
      }
    ],
    "Stop": [
      {
        "hooks": [
          {
            "type": "command",
            "command": "python3 -I ./hooks/protocol-check.py",
            "timeout": 10
          }
        ]
      }
    ],
    "PostToolUse": [
      {
        "matcher": "Write|Edit|MultiEdit",
        "hooks": [
          {
            "type": "command",
            "command": "python3 -I ./hooks/handoff-guard.py",
            "timeout": 10
          }
        ]
      }
    ]
  }
}
```

如果嫌整段交接条太吵，可以把 SessionStart 的注入换成一行指针：

```bash
echo "[存档] 交接条：$PWD/assistant/HANDOFF.md（需要时 Read，阶段完成写回）"
```

这是一条可选路线：指针省 token，但更依赖模型看到提示后主动读；完整注入更稳，但每会话多几千 token。两种都能配合上面的 Stop 协议检查。

## 评分变化

| 维度 | 原来 | 现在 | 依据 |
|---|---:|---:|---|
| 透明、可审计 | 9 | 9.5 | 协议日志 + 交接条版本记录 |
| 可移植 | 9 | 9.5 | 仍是纯文本 + 标准库 |
| 自动化 | 7 | 9 | 指针/注入、捕获、协议检查、巡检、守卫 |
| 可靠性 | 5 | 8 | 协议拦截一次 + 版本记录；仍非强锁 |
| 检索 | 5 | 7.5 | 有巡检和上限；仍无语义检索 |
| 成本 | 8 | 8 | 注入可整段可一行，索引仍每轮加载 |
| 隐私 | 7 | 8 | 脱敏 + 本地存储 |
| 可验证性 | 7 | 9.5 | selftest + CI |

**综合 7 → 8.5。**

## 已知边界

- **不是强锁**：`handoff-guard` 只记录版本，不阻止两个会话同时写；真正的乐观锁需要 PreToolUse 版本比对。
- **不是语义检索**：`memory-lint` 只能发现索引问题，不能判断「该读哪条记忆」；超过约 100 条后建议分层索引或语义检索。
- **Bash 读写不识别**：协议检查只认 Read/Write/Edit 类工具，不解析 `cat` / `sed` / heredoc。
- **钩子仍是提示**：模型可以无视 Stop 的拦截理由；协议检查只保证「至少被提醒一次」。

## 测试

```bash
python -I hooks/selftest.py
```

覆盖：

- 协议检查：未读未写拦截一次、同会话第二次放行、读过即放行；
- 记忆巡检：缺失、未索引、重复、缺字段、超长行、干净目录；
- 交接条守卫：版本记录、超限提醒、小文件不提醒。
