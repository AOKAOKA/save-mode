# 可选增强：版本化存档、按需读档与项目记忆

最小版仍只靠规则和纯文本，不需要钩子。下面的增强适用于 Claude Code，使用 Python 3.10+ 标准库；文件锁要求 POSIX 环境（Linux、macOS、Android 或 WSL）。不需要联网或调用模型来运行脚本。

## 接入

1. 先按[基础指南](guide.md)安装模板。把仓库的 `hooks/` **整个目录**复制到工作区，辅助模块也要一起复制。
2. 将[钩子示例](../hooks/settings.example.json)合并到工作区的 `.claude/settings.local.json` 或 `.claude/settings.json`，保留现有设置。首次使用也可直接复制示例。用单行路径时，**手动移除 `SessionStart` 中旧的全文注入命令**（例如旧版配置的 `handoff-inject.py` 或 `memory-index-sync.py` 命令项）——不要同时配置两种开场。若你曾自行添加过 `PostToolUse` 交接条审计类钩子，也不要和新的存档入口混用。
3. 在工作区开新会话：开场应只出现一行交接条路径。闲聊不应被提醒；明确说「继续上次任务」，助手应在需要时读交接条。版本化存档的工作区规则可参考[模板](../templates/CLAUDE.md)。如果宿主禁用了项目钩子，继续按规则手动读档，并在终端使用存档命令即可。
4. 仓库的忽略规则不随模板自动复制。若目标工作区也是 Git 仓库，请把 `assistant/.hooks/`、`.claude/settings.local.json`、`.memory-index.lock` 和 `.save-mode-*` 加入原有的忽略规则，不要提交收件箱、备份、私有记忆或草稿。

从目标工作区执行下面的示例。其他工作目录可以对存档和检索命令显式指定 `--workspace`。

## 保存和恢复

```sh
python3 -I hooks/handoff-store.py read
```

第一行是包含 `revision` 的 JSON，后面是对应的 Markdown 正文。把正文复制到**独立草稿**后编辑，不要把第一行 JSON 写进草稿。每个写入者用不同的草稿；不要直接编辑共享交接条。用实际版本和草稿路径替换下面的占位符：

```sh
python3 -I hooks/handoff-store.py save --expect '<revision>' --from '<draft-path>'
python3 -I hooks/handoff-store.py history
python3 -I hooks/handoff-store.py restore --expect '<current-revision>' --version '<backup-version>'
```

- `save` 在同一把锁内核对版本、备份旧档并原子替换；正文相同会返回 `unchanged`，不制造新版本。正文须是非空 UTF-8，最多 120 行 / 12,000 字节。
- **退出码 3**表示冲突，当前文件和草稿都不会被覆盖。重读最新正文、合并双方改动，再用新版本保存；不要只换版本号盲重试。
- `history` 返回备份版本与路径。恢复也要核对当前版本和备份哈希，并备份恢复前的文件。若当前文件编码损坏，`read` 返回 `unreadable` 和当前版本，仍能用这个版本恢复完好的备份。`save`／`restore` 命令自身不清理旧备份；但日常维护入口 `save-mode-maintenance.py` 默认会清理更旧的 store 备份版本、只保留最近 50 个（可用 `--keep` 调整，先用 `--dry-run` 预览）。需要更长历史请调大 `--keep` 或另做外部备份。
- 示例中的 `PreToolUse` 钩子拒绝 `Write`／`Edit`／`MultiEdit` 直接覆盖交接条，其他文件照常编辑。**它不是权限沙箱**：编辑器、普通 shell 重定向和没有挂钩子的客户端不会参与锁；所有写入者必须走同一个存档入口，才能保证互不覆盖。

## 开场与续接检查

`SessionStart` 只发指针，不注入正文，也不自动选择上一次的项目。对已提示过的会话不重复 `resume` 提示；`compact` 重发指针。新请求优先，确实续接或需要前情时才读。若检测到存档备份超过 7 天未更新，指针后会追加一行提醒（备份目录取 `$SAVE_MODE_BACKUP_DIR`、`assistant/.hooks/backup-dir` 标记或 `<workspace>/backups`）。年龄按目录里最新的 **`*.tar.gz` 或 `*.tgz`** 文件的修改时间计算；若你的备份脚本输出 `.zip` 等其它扩展名，提醒不会触发。

`Stop` 最多从 transcript 尾部读 **2 MiB**，只检查能确认边界的最新一轮。只有明确续接（如「继续上次任务」或 `continue where we left off`）且未确认读档成功时，才发一次**不拦截回复**的提示。普通闲聊不会提示。用调用 ID 匹配工具结果：未完成、失败或空读不算成功；结构化的存档回执单独标记为已保存、已恢复或未变化，不当作已读。任意 shell 读写不在检测范围。检查按用户轮次记录，压缩边界之前的读档不视为当前证据，不依赖需要在压缩时清理的全会话标记。最近 200 条相关检查写到 `assistant/.hooks/protocol/checks.jsonl`，不保存原文。

## 项目记忆：选范围后查关键词

项目代号只用小写字母、数字、连字符，比如 `release`。在 `assistant/project-memory/release/` 放该项目的索引和已确认的事实，每条事实一个文件；索引使用 `- [标题](note.md) — 一句话摘要`。项目索引引用同目录内的 Markdown 文件，不跨目录；外部 URL 可以做参考链接，但不会当作记忆文件。

```sh
python3 -I hooks/memory-find.py --project release 发布 窗口
python3 -I hooks/memory-find.py --shared 部署
python3 -I hooks/memory-lint.py --memory-dir assistant/project-memory/release --strict
```

检索标题、文件名和摘要，关键词须全部匹配，默认最多返回五个绝对路径。它默认不读取正文，也不自动扩查其他项目；显式加 `--body` 时，若索引命中不足 `--limit`，会继续扫描同目录下不超过 256 KB 的常规 `.md` 正文（跳过索引文件与符号链接），正文命中输出 `路径:行号: 片段`。`--shared` 和巡检默认优先使用工作区的 `memory/`，否则尝试 Claude 的项目记忆目录；可用 `--memory-dir` 显式指定。已有记忆不自动迁移。索引同步和巡检都按需手动跑，开场不会读、写或扫描索引。`--strict` 只因断链、漏索引、重复、必要元数据缺失等结构问题返回 1；超长、条目多和陈旧只是整理建议。

## 记忆热/冷分层（可选）

- `memory/MEMORY.md` 是每会话注入的热记忆，建议 ≤3000 字；`memory/MEMORY-INDEX.md` 是冷索引，不自动注入。
- `memory-find.py --shared` 同时搜两份；`memory-index-sync.py` 默认 `--target auto`：有冷索引写冷索引，否则写热索引；`--target hot/cold` 可强制，`--prune` 清理对应记忆文件已不存在的索引行。默认只增不改；显式加 `--refresh` 会用各文件 frontmatter 的 `description` 覆盖已有索引行的描述（**保留原索引标题不改成英文 slug**），与 `--dry-run` 同用可预览 `REFRESH` 项；`--only <文件.md>`（可重复传多个）只刷新指定文件。**注意**：若你的索引描述是人工精简的摘要（通常比 frontmatter 更短），不要把全量 `--refresh` 当日常维护跑，以免覆盖掉精炼摘要；建议用 `--only` 定点同步。
- `memory-lint.py` 在启用冷索引后把热记忆超预算算结构错误；单索引工作区只提醒。它还扫描不可见 Unicode/注入模式、近似重复，并让 `pinned: true` 的记忆不参与 stale 提醒。
- 整理建议（`advice`）：`memory-lint.py` 还单独列出「整理建议」——正文含 ≥2 处「追加」的流水账段（`--advice-append-min`）、正文超 3500 字（`--advice-body-chars`）、正文相似度在 0.6～0.9 之间的合并候选对（`--advice-dup-low`，上限随 `--dup-threshold`）；三项均跳过 `pinned` 记忆，对应参数设 `0` 可关闭；另有索引描述与 frontmatter `description` 不一致的提示（`--advice-index-drift` **默认 `0` 关、设 `1` 开**——因为人工精简摘要型索引与 frontmatter 不同属正常；仅适用于「索引描述完全由 frontmatter 生成」的工作流，需要时配合 `--only` 定点同步）。正文读取上限为 1 MB。`advice` 不写入 `errors`/`warnings`、不影响 `--strict` 退出码，脚本不改写记忆正文；`--verbose`（维护脚本默认带）或 `--advice` 打印前 15 条，`--json` 的 `advice` 字段含全部。
- 迁移：先备份 `memory/`，把原 `MEMORY.md` 复制为 `MEMORY-INDEX.md`，再把 `MEMORY.md` 精简为热记忆；跑一次 `memory-lint.py --strict`。

## 会话检索（可选）

先建索引：

```sh
python3 -I hooks/session-index.py
```

查询：

```sh
python3 -I hooks/session-search.py 关键词
python3 -I hooks/session-search.py --sessions
python3 -I hooks/session-search.py --role assistant 回滚
python3 -I hooks/session-search.py --after 2026-12-13 --prefer-text PATCHED
python3 -I hooks/session-search.py --stats
python3 -I hooks/session-search.py --any 关键词一 关键词二
```

- 会话检索需要 **SQLite ≥ 3.34**（内置 FTS5 `trigram`）；不满足时仅会话索引不可用，其它功能不受影响。
- 索引只读 Claude JSONL；工具输出默认截断 2048 字符、文本默认截断 4096 字符（`--max-tool-chars` / `--max-text-chars` 可调）、`Write`/`Edit` 正文不入索引、落库前脱敏（覆盖常见密钥前缀、Bearer、带前缀的环境变量键如 `OPENAI_API_KEY`、`DB_PASSWORD`、JWT、PGP/PEM 私钥块等，但仍属尽力而为）。
- 增量正确性：除 `size`/`offset` 外记录 inode 与文件头/尾 sha1 指纹；遇到截断、等长原地改写、rewind/压缩重写或文件替换会整文件重扫清理旧行，纯追加仍是增量。旧库自动 `ALTER TABLE` 补列，首次运行会重扫一遍已有会话以建立指纹（无需手动 `--rebuild`）。
- 检索方式：纯字母数字/中文且长度 ≥3 的词走 FTS trigram（0 命中不做多余 LIKE 全表回扫）；含连字符/点等标点（如 `deepseek-v4.1`）、短词或 1–2 字中文自动走 `LIKE` 子串匹配（trigram 会按标点切分词元，LIKE 才能保证型号名召回）。
- 库在 `assistant/.hooks/sessions.db`，权限 0600；不要放进共享目录、备份或仓库。
- 首次需手动建库；之后 `save-mode-maintenance.py` 在库存在时自动增量，`--session-index` 可强制创建，`--skip-session-index` 可跳过。
- `--prune-missing` 清理已删除 jsonl 的残留行（缺失文件输出会区分「有快照兜底／无快照」，并提示 prune 会删索引记录）；`--prune-older-than DAYS` 删除超过 N 天的消息；两者清理后都会重建 FTS5（`INSERT INTO messages_fts(messages_fts) VALUES('rebuild')`）再 `VACUUM`，否则旧 FTS 段不会回收空间。清理前默认用 `VACUUM INTO` 在库旁留一份 `sessions.db.pre-prune.bak` 快照（0600，可用 `--no-pre-prune-snapshot` 关闭）；加 `--archive-missing`（别名 `--archive-pruned`）会先把待删行导出为私有 `assistant/.hooks/session-archive/` 下的 `*.jsonl.gz`（目录 0700、文件 0600）再删，并在同目录 `manifest.json`（0600）追加时间、文件名、来源、行数与 sha256，可用 `--archive-dir` 指定目录。`--sessions` 列出会话；`--stats` 查看索引数量、体积和最后索引时间（并统计归档文件数/体积/manifest 行数）；`--prefer-text` 让结论优先于工具输出；`--any` 改为匹配任一关键词；`--include-archives`（或 `--archive-dir DIR`）额外按需扫描导出的 gzip 归档（只读、有大小与行数上限，命中带 `source_file` 原路径）；`--only-archives` 只搜归档不查 `sessions.db`。

## 会话预览（单独启用）

如果需要会话尾部的短预览，将下面的项合并到现有设置的 `hooks` 对象；它**不在默认示例中**。

```json
{
  "hooks": {
    "SessionEnd": [
      {
        "hooks": [
          {
            "type": "command",
            "command": "python3 -I \"$CLAUDE_PROJECT_DIR/hooks/session-end-capture.py\"",
            "timeout": 10
          }
        ]
      }
    ]
  }
}
```

默认保留最近 **7 天、最多 100 个会话、每段最多 600 字符**，每个会话只留最新的成对文本预览。用原答复时间计龄，不因反复关闭会话而延长。可以设置 `--retention-days`（1–30）、`--max-records`（1–200）、`--preview-chars`（1–1,200）。移除这条钩子，或在命令末尾加 `--disabled`，即可停止捕获。已有预览在下次捕获钩子运行（含 `--disabled`）或手动跑 `python3 -I hooks/session-end-capture.py --prune` 时裁剪；没有定时任务。使用自定义参数时，手动裁剪也传入相同参数。

预览保存在 `assistant/.hooks/session-inbox.jsonl`，不自动注入模型或写入长期记忆。脱敏尽力而为，不能替代避免输入敏感数据。脚本不改写原始会话日志，也不修改旧版本留下的 `session-inbox.jsonl.1`；若曾产生旧归档请单独检查和清理。需要时可手动运行 `session-start-context.py` 查看待阅数量（最早一条超过 1 天会显示积压天数），`session-ack.py` 只标记已阅，不删除数据。已阅标记 `assistant/.hooks/last-seen` 默认写成 JSON 映射（`session_id` → 该会话当前预览的 `ts`）：只有会话产生了新预览（`ts` 变化）才重新算待阅，因此「答复较早但进程很晚才结束」的会话不会被误跳过。兼容旧的纯时间戳格式文件；显式 `--ts`（不带 `--session`）仍写旧式时间戳标记（非法时间戳返回 1 不写入），`--session <id>` 只确认指定会话，`--dry-run` 只预览不写。

## 日常维护

```sh
python3 -I hooks/save-mode-maintenance.py
python3 -I hooks/save-mode-maintenance.py --archive --days 7
python3 -I hooks/save-mode-maintenance.py --backup --backup-tool assistant/tools/save-mode-backup.py
```

- `save-mode-maintenance.py` 依次检查交接条余量（超过 12,000 字节或 120 行报错，余量低于 1,500 字节提醒，单条「当前主线」超过 1,000 字节点名提醒）、`handoff-store` 旧版本（默认保留 50）、记忆巡检、索引缺漏、会话索引（库存在时；超过 300 MB 会提醒可用 `--rebuild --max-tool-chars 2048 --max-text-chars 4096` 重建，或用 `--prune-older-than DAYS` 清理过旧消息）、待阅预览和备份年龄（仅认 `*.tar.gz` / `*.tgz`）。归档、prune、索引同步子命令非零退出码会列入「提醒」。默认 workspace 遵循 `CLAUDE_PROJECT_DIR`（可 `--workspace` 指定）。
- 维护 `--dry-run`：只预览不写入——prune 不删文件（`[dry-run] 删除 …`），不执行会话索引写库、会话快照与 `--backup` 外部脚本（打印 `[dry-run] …` 提示），索引同步照旧只 dry-run；单独 `--dry-run` 不动交接条，加 `--archive --dry-run` 才额外打印将归档的条目。
- 会话快照：维护默认把现存会话 jsonl 增量 gzip 快照到 `assistant/.hooks/session-snapshots/`（目录 0700、文件 0600，`snapshots.json` 记录 size/mtime/sha256；仅源文件变化时重写，源文件被删后快照保留；`--skip-session-snapshots` 关闭；超过 100 个文件或 500 MB 提醒）。
- `handoff-archive.py` 默认只移动「最近决定」「最近踩过的坑」中带 `YYYY-MM-DD` 且早于 `--days` 的条目（连同缩进子行整块移动）；加 `--include-mainline`（维护 `--archive` 默认带上）时，也会归档「当前主线」中标题带**完整 `YYYY-MM-DD`** 且早于 `--mainline-days`（默认 14）的条目及缩进子行；无年份的裸 `MM-DD` 默认不动（防跨年/截止日猜错年份），确有需要时显式加 `--allow-short-date`。
- 超限兜底 `--max-bytes`（默认 0 关闭）：按常规规则搬完仍超 `--max-bytes` 或 120 行时，继续把「最近决定／最近踩过的坑／当前主线」中尚未选中的 `- ` 条目块（无论有无日期）整块搬走，直到降到阈值内。搬运顺序：带「已终止／已完成／收官」等完成标记的条目 → 超过 7 天的旧日期条目 → 非主线无日期条目 → 主线条目（同档先按日期从旧到新，无日期再按体积从大到小），避免按文件顺序先搬活跃主线。维护 `--archive` 在交接条 > 10,000 字节或 > 100 行时自动带 `--max-bytes 9000` 救援（可用 `--archive-max-bytes` 指定；`--mainline-days` 透传）。
- 归档安全性：先原子写入 `HANDOFF-archive.md`（0600），再通过 `handoff-store` 版本校验更新交接条；若版本冲突（退出码 3）或保存失败，自动回滚归档文件到写入前状态。HANDOFF 或归档路径为符号链接时拒绝执行（退出码 1）。
- `handoff-prune.py` 按修改时间保留最近 N 个 **store 版本命名格式**（`<64位hex>-<24位hex>.md`）的备份文件，目录里的其它 `.md`、符号链接、子目录一律不动；写入删除在同一备份锁内完成，`--dry-run` 只打印将删除的文件。
- `memory-index-trim.py` 默认读取记忆目录（`<workspace>/memory/` 优先，可用 `--workspace` / `--memory-dir` 指定）下的 `MEMORY-INDEX.md`（无则 `MEMORY.md`），把超长描述在首段内按 `；` 第一段、`，` 其次或硬截断压短（不会丢掉超长首段去取短尾段）；写入持 `.memory-index.lock` 原子替换。默认 `--max-chars 140`，先跑 `--dry-run` 检查。
- `--backup` 调用 `--backup-tool` 指定的 Python 脚本，并传入 `--workspace` 与 `--out`；找不到工具时只提醒。加 `--backup-keep N` 时透传 `--keep N`（默认由备份工具决定，本仓库备份工具默认 5）。加 `--r2-upload`（别名 `--upload-r2`）时向备份工具透传 `--r2-upload`，加 `--no-r2-upload` 时显式透传 `--no-r2-upload`，都不传则保持工具默认（本仓库备份工具默认仅本地）；上传由你自己的脚本负责，仓库不绑定具体云服务。备份目录取值顺序：`--backup-dir` > `$SAVE_MODE_BACKUP_DIR` > `assistant/.hooks/backup-dir`（备份工具可写入实际输出目录）> `<workspace>/backups`。备份目录内需生成 `*.tar.gz` 或 `*.tgz` 文件才会被「备份年龄」检查识别。

## 本地验证

```sh
python3 -I hooks/selftest.py
```

自检只使用临时文件，覆盖并发保存与恢复、续接检查、项目检索隔离、热/冷记忆、会话索引与清理、巡检、预览留存、维护入口与安装示例；CI 会执行这份自检。不需要连接 Claude 服务或提供密钥。
