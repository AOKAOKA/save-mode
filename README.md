# 存档模式（Save Mode）

[简体中文](README.md) | [English](README.en.md)

让 AI 助手换会话不丢状态。

**会话是草稿纸，工作区是存档点；会话可换，状态不换。**

---

## 这是什么

大模型的上下文窗口有硬上限，超限后的自动总结是有损压缩。长会话还会带来成本上升和注意力稀释。

存档模式不追求让单个会话无限长，而是把跨会话需要的状态外置到文件：

- **规则文件**：告诉助手续接时读交接条、阶段完成就写回；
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
│   └── reliability.md    # 版本化存档与可选钩子
├── templates/            # 可复制的空白骨架
│   ├── CLAUDE.md
│   ├── assistant/
│   │   ├── HANDOFF.md
│   │   ├── HANDOFF-archive.md
│   │   └── persona.md
│   └── memory/
│       ├── MEMORY.md
│       ├── MEMORY-INDEX.md
│       └── example.md
└── hooks/                # 可选的自动化脚本
    ├── settings.example.json
    ├── handoff-store.py
    ├── handoff-archive.py
    ├── handoff-prune.py
    ├── memory-index-trim.py
    ├── save-mode-maintenance.py
    ├── memory-find.py
    ├── selftest.py
    └── …
```

## 钩子（可选）

使用 Claude Code 时，可把 `hooks/` 整体复制到工作区，把[配置示例](hooks/settings.example.json)合并到工作区的 `.claude/settings.local.json` 或 `.claude/settings.json`。脚本只依赖 Python 3.10+ 标准库（会话检索另需 SQLite ≥ 3.34 的内置 FTS5 trigram）；并发写入需要 POSIX 文件锁（Linux、macOS、Android 或 WSL），**Windows 原生不支持钩子，请使用 WSL**。命令示例按 `python3` 书写，若系统只有 `python` 请自行替换。无需启用钩子也能使用基础版。

- **按需读档**：开场只给一行路径。明确续接且未确认读档成功时提醒一次，不拦截回复。
- **版本化保存**：锁内检查当前版本、备份旧档并原子写入；有冲突先合并，再保存。
- **记忆热/冷**：`MEMORY.md` 只留常驻规则与当前主线，其余进不自动注入的 `MEMORY-INDEX.md`；按需检索，控制每会话固定 token。
- **项目记忆**：按选定项目查关键词；索引巡检区分结构错误与整理建议。
- **会话检索**：可选的 FTS5 索引，按关键词找回历史命令、报错和结论；支持 `--stats` 健康检查与 `--any` 任一关键词，默认不启用。
- **会话预览**：可单独启用短期留存，不默认捕获对话片段。
- **日常维护**：一条命令检查交接条余量、旧版本备份、记忆巡检、索引缺漏、会话索引（启用后）、待阅预览和备份年龄；可选用 `--archive` 按日期归档旧条目、`--backup` 接自己的备份脚本。

详见[增强版接入和使用说明](docs/reliability.md)。开新会话可确认是否收到 `[Save Mode]` 路径提示；若客户端禁用项目钩子，仍可手动读档并使用版本化保存。`python3 -I hooks/selftest.py` 可离线跑回归测试。

## 维护规则

- 日常维护跑 `python3 -I hooks/save-mode-maintenance.py`，把余量、备份、记忆、索引、会话索引和预览一次查完；
- 交接条控制在 120 行 / 12,000 字节（约 12KB） 以内，旧内容移到归档；
- 记忆索引一行一句话；热记忆控制在 3000 字内，过时的合并或删除；
- 未启用版本化存档时，只让一个会话写交接条；启用后，所有写入者走存档入口；
- 人格卡只追加补丁，改正文先确认。

## 适用与不适用

**适用**：长期项目、需要跨会话保持进度、愿意花十分钟搭一次的人。

**不适用**：一次性问答、没有文件系统的纯网页聊天（可以把交接条和索引放一个文档里，每次粘贴）。

## 相关

- 原理：《存档模式：让 AI 助手换会话不丢状态》<https://blog.aokaoka.top/posts/3c219438.html>
- 实践版：《存档模式实践版：10 分钟搭一套换会话不丢状态的工作区》<https://blog.aokaoka.top/posts/c6621738.html>

## 许可

[MIT](LICENSE)
