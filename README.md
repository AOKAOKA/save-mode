# 存档模式（Save Mode）

[简体中文](README.md) | [English](README.en.md)

让 AI 助手换会话不丢状态。

**会话是草稿纸，工作区是存档点；会话可换，状态不换。**

---

## 这是什么

大模型的上下文窗口有硬上限，超限后的自动总结是有损压缩。长会话还会带来成本上升和注意力稀释。

存档模式不追求让单个会话无限长，而是把跨会话需要的状态外置到文件：

- **规则文件**：告诉助手每次开场先读交接条、阶段完成就写回；
- **交接条**：记录当前主线、进行中、最近决定、待办、坑、指针；
- **记忆库**：一文件一事实，索引一行一条；
- **人格卡**：正文归你，AI 只能在补丁区追加。

全部是纯文本，不依赖任何插件。换电脑、换客户端，拷走目录就能用。

## 快速开始

```bash
# 1. 复制模板到你的工作区
cp -r templates/. /path/to/your/workspace/

# 2. 打开 CLAUDE.md，确认开场/收尾规则符合你的习惯

# 3. 开新会话，直接说「继续」
```

最小版本只需要 `CLAUDE.md` + `assistant/HANDOFF.md`。完整步骤见 [docs/guide.md](docs/guide.md)。

## 目录结构

```text
save-mode/
├── README.md
├── LICENSE
├── docs/
│   ├── guide.md          # 完整实现指南
│   └── reliability.md    # 可靠性增强：从 7 到 8.5
├── templates/            # 可复制的空白骨架
│   ├── CLAUDE.md
│   ├── assistant/
│   │   ├── HANDOFF.md
│   │   ├── HANDOFF-archive.md
│   │   └── persona.md
│   └── memory/
│       ├── MEMORY.md
│       └── example.md
└── hooks/                # 可选的自动化脚本
    ├── handoff-inject.py
    ├── memory-index-sync.py
    ├── memory-lint.py
    ├── protocol-check.py
    ├── handoff-guard.py
    ├── session-start-context.py
    ├── session-end-capture.py
    ├── session-ack.py
    └── selftest.py
```

## 钩子（可选）

`hooks/` 里是给 Claude Code 用的会话钩子脚本：

| 脚本 | 作用 |
|---|---|
| `handoff-inject.py` | 注入交接条，带 120 行 / 12KB 硬上限 |
| `memory-index-sync.py` | 给记忆索引补缺失条目，只增不改 |
| `memory-lint.py` | 索引巡检：缺失、未索引、重复、缺字段、超长、过期 |
| `protocol-check.py` | Stop 兜底：本会话没读/没写交接条时拦截一次 |
| `handoff-guard.py` | PostToolUse：记录交接条版本，超限提醒归档 |
| `session-start-context.py` | 提示有几条未归档会话 |
| `session-end-capture.py` | 会话结束时捕获交接素材（脱敏后写入 JSONL） |
| `session-ack.py` | 标记已处理 |

在项目的 `.claude/settings.json` 里配置：

```json
{
  "hooks": {
    "SessionStart": [
      {
        "hooks": [
          {
            "type": "command",
            "command": "python3 -I ./hooks/memory-index-sync.py; f=./assistant/HANDOFF.md; [ -f \"$f\" ] && { echo '## 上次交接'; echo; python3 -I ./hooks/handoff-inject.py --file \"$f\"; }",
            "timeout": 10
          }
        ]
      }
    ],
    "SessionEnd": [
      {
        "hooks": [
          {
            "type": "command",
            "command": "python3 -I ./hooks/session-end-capture.py",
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

### 先验证它真的跑了

**配了不等于跑了。** 开一个新会话，问助手「你这次开场有没有收到 `## 上次交接`」。没有就检查配置层级、客户端是否屏蔽项目配置、命令能否手动执行。

部分 Claude Code 发行版会用 `--setting-sources ""` 启动，用户级和项目级钩子、`CLAUDE.md` 全部不加载。这种情况不要继续折腾钩子，把「开场先读交接条」写进你能控制的规则位置，靠协议手动读，一样能用。

## 可靠性增强（7 → 8.5）

如果钩子已经跑通，但担心模型漏读/漏写交接条、记忆索引腐化、交接条悄悄超限，见 [docs/reliability.md](docs/reliability.md)。它补三个钩子：

- `protocol-check.py`：Stop 时检查本会话有没有读/写交接条，没有就拦截一次；
- `memory-lint.py`：巡检记忆索引的缺失、未索引、重复、缺字段、超长、过期；
- `handoff-guard.py`：记录交接条每次写入的版本，超限时提醒归档。

跑 `python -I hooks/selftest.py` 可以离线验证这三个钩子。

## 维护规则

- 交接条控制在 120 行 / 12KB 以内，旧内容移到归档；
- 记忆索引一行一句话，过时的合并或删除；
- 同一时间只开一个会话写交接条，避免并发覆盖；
- 人格卡只追加补丁，改正文先确认。

## 适用与不适用

**适用**：长期项目、需要跨会话保持进度、愿意花十分钟搭一次的人。

**不适用**：一次性问答、没有文件系统的纯网页聊天（可以把交接条和索引放一个文档里，每次粘贴）。

## 相关

- 原理：《存档模式：让 AI 助手换会话不丢状态》<https://blog.aokaoka.top/posts/3c219438.html>
- 实践版：《存档模式实践版：10 分钟搭一套换会话不丢状态的工作区》<https://blog.aokaoka.top/posts/c6621738.html>

## 许可

[MIT](LICENSE)
