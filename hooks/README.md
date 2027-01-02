# Legacy hooks 目录

存档模式 2.0 已把通用脚本迁移到 `../scripts/`，本目录仅保留兼容说明。

如果需要自动焦点摘要、自动备份和会话预览：

1. 把 `../scripts/*.py` 复制到工作区的 `hooks/`；
2. 把 `../scripts/settings.example.json` 合并到工作区设置；
3. 按当前工作区路径改写命令中的绝对路径。

技能本身不依赖本目录；没有钩子时仍可手动读档、编辑 HANDOFF 和运行 checkpoint。
