# Save Mode Skill

[简体中文](README.md) | English

An installable skill for cross-session state: current focus, todos, long-term memory, and encrypted backups in plain Markdown.

**Sessions are scratch paper; the workspace is the save file.**

> Current version **v1.7.5**: 104 offline regression tests, verified on Linux, C locale, native Windows, and the DSH desktop. This release hardens rollback paths and symlink handling, upgrade crash transactions, recursive-backup prevention, passphrase rotation, restore permissions and rollback, UTF-8 stdin, and the Windows launcher.

## Install as a skill

Claude Code:

```bash
python3 scripts/install.py --source . --target ~/.claude/skills/save-mode
```

Windows:

```powershell
python scripts\install.py --source . --target "$env:USERPROFILE\.claude\skills\save-mode"
```

The installer creates `INSTALL-MANIFEST.json` for safe uninstall and workspace-setting restoration.

Then use:

```text
/save-mode resume
/save-mode save Finished login; next: API integration
/save-mode memory --name project-state --description Current project state --body Confirmed fact
/save-mode review
/save-mode doctor
/save-mode maintain
/save-mode backup --quick
/save-mode backup
/save-mode restore
```

Other Agent Skills clients can install the same directory layout. Clients without skill support can still run the scripts under `scripts/` directly.

### DeepSeek Harness (DSH) desktop / CLI

Verified on Windows with DSH `0.4.0-rc.1` desktop GUI: the native `skill` tool loads `save-mode` and `resume` succeeds without any hooks.

**Recommended layout: install once to a stable real directory, then expose a project link — no global `cordis.patch.yml` edit needed.**

DSH desktop scans `<project>/.agents/skills` and `<project>/.dsh/skills` by default. On our test machine, adding `customSkillDirs` under `skill-filesystem` in `desktop/cordis.patch.yml` worked for headless CLI runs, but the desktop GUI's `skill` tool still reported `skill "save-mode" is unknown`. A project entry at `<project>/.agents/skills/save-mode` was picked up immediately.

Windows PowerShell (directory junctions do not require admin rights):

```powershell
python scripts\install.py --source . --target "$env:USERPROFILE\.claude\skills\save-mode"
$ws = "D:\path\to\your-workspace"
New-Item -ItemType Directory -Force "$ws\.agents\skills" | Out-Null
New-Item -ItemType Junction -Path "$ws\.agents\skills\save-mode" -Target "$env:USERPROFILE\.claude\skills\save-mode"
```

macOS / Linux: use a symlink (`ln -s ~/.claude/skills/save-mode <project>/.agents/skills/save-mode`) or install the skill straight into `<project>/.agents/skills/save-mode`.

Notes:
- **Test in a new chat**: ask DSH to load `save-mode` via the `skill` tool and run resume. Reading/writing memory, handoff, and encrypted backups all work through the CLI without hooks.
- **Update only the real target**: run `install.py --target <real-skill-dir> --force` against the body directory, never against the junction/symlink path. Likewise never pass a link path to `uninstall.py`.
- **Remove links safely**: on Windows remove a junction with `cmd /c rmdir "<link>"` (removes only the link, never `Remove-Item -Recurse` on Windows PowerShell 5.1); on POSIX use `unlink <link>`.
- **Avoid overwriting Windows DSH hook settings**: `hooks upgrade` writes POSIX-style commands (`python3` with `$CLAUDE_PROJECT_DIR`) into `.claude/settings*.json`. Do not point it at a Windows `hooks/settings.windows.json` used by DSH's hook bridge unless you have adapted the commands.
- **Optional SessionStart focus in DSH**: DSH's `hooks-claude-code` bridge only injects JSON `hookSpecificOutput.additionalContext` (plain-text stdout is ignored). Pass `--json-context` to `session-start-pointer.py` in the SessionStart command inside your DSH settings JSON and restart DSH afterwards (the bridge reads `configPath` once at startup). Claude Code works with the default plain-text output without this flag.

Already using an older Save Mode setup? After installing the skill, upgrade workspace hooks directly (dry-run by default, lossless rollback available); see [docs/migration.md](docs/migration.md) (Chinese):

```bash
python3 -I scripts/save-mode --workspace . hooks status
python3 -I scripts/save-mode --workspace . hooks upgrade
python3 -I scripts/save-mode --workspace . hooks upgrade --yes
python3 -I scripts/save-mode --workspace . hooks rollback --yes   # restores pre-upgrade scripts and settings
```

Custom hooks and files stay untouched; no database migration or deletion is required.

## Updating an existing installation (manual or AI-assisted)

Always update through the installer — never `cp` over an installed skill directory, because stale hashes in `INSTALL-MANIFEST.json` will block safe uninstall:

```bash
python3 -I scripts/install.py --source <new-repo-dir> --target ~/.claude/skills/save-mode --force
python3 -I ~/.claude/skills/save-mode/scripts/save-mode --workspace <workspace> doctor
```

The installer backs up the previous skill into `save-mode-install-backups/`, swaps transactionally, and regenerates the manifest without touching `CLAUDE.md` or memory. To also update workspace hooks, preview with `save-mode --workspace <workspace> hooks upgrade` and run with `--yes` (`hooks rollback --yes` restores the previous state).

**Hand the repo to an AI:** give it this repository URL or local directory plus this prompt:

> Follow the section "更新现有安装（给 AI 的固定流程）" in `SKILL.md` to update the installed Save Mode skill and current workspace hooks. Use `install.py` and `save-mode hooks` scripts only — do not `cp` over files, and do not change my `CLAUDE.md`, custom hooks, or memories. Run `doctor` and `selftest.py` afterwards and report evidence and rollback paths.

## What it solves

Language models have limited context and lossy summarization. Save Mode externalizes state into files:

- `assistant/HANDOFF.md`: current focus, todos, pointers;
- `assistant/SAVE-MODE.md`: lightweight workflow;
- `memory/`: one fact per file;
- `backups/`: restorable encrypted backups.

Version 2.0 separates state continuity from delivery ceremony: casual chats do not require reading or writing the handoff or running a full audit.

## Structure

```text
save-mode/
├── SKILL.md
├── VERSION
├── CHANGELOG.md
├── references/
│   ├── workflow.md
│   └── format.md
├── scripts/
│   ├── save-mode-checkpoint.py
│   ├── session-start-pointer.py
│   ├── handoff-store.py
│   ├── save-mode-maintenance.py
│   ├── backup.py
│   ├── restore.py
│   ├── selftest.py
│   └── …
├── templates/
│   ├── CLAUDE.md
│   └── assistant/
│       ├── SAVE-MODE.md
│       ├── HANDOFF.md
│       ├── HANDOFF-archive.md
│       └── persona.md
├── docs/
│   ├── guide.md
│   └── reliability.md
└── hooks/
    └── README.md          # legacy hooks compatibility note
```

## Clients without hooks

The skill does not require hooks. Any client that can read files or run commands can:

1. Put `templates/START-HERE.md` in the workspace or custom instructions;
2. Use the `scripts/save-mode` CLI;
3. Without command execution, read and write Markdown directly.

Automatic memory is driven by client instructions at the end of meaningful work, not by a SessionEnd hook.

## Safe uninstall

```bash
# Inspect only
python3 scripts/save-mode --workspace . uninstall

# Remove the skill directory
python3 scripts/save-mode --workspace . uninstall --yes
```

Dry-run is the default. The uninstaller backs up the skill first and removes only the skill directory; workspace files, memory, HANDOFF, backups, and configuration are untouched. `__pycache__` and similar generated files do not block uninstall. If `--apply-workspace` was used, the previous rule files are restored; later user edits are kept unless `--force-restore-workspace` is passed. Modified skill files require `--force`. Optional `--remove-workspace-hooks` removes only hooks whose hashes exactly match the install manifest.

## Optional hooks

The skill does not require hooks. For automatic focus summaries, pre-edit backups, and session previews:

1. Copy `scripts/*.py` into the workspace `hooks/`;
2. Merge `scripts/settings.example.json` into workspace settings;
3. Rewrite command paths for the current machine.

Scripts use only the Python 3.10+ standard library. Install, uninstall, and state writes use a cross-platform lock, so Linux, macOS, Android, and native Windows are supported.

## Audit levels

| Level | Scenario | Requirement |
|---|---|---|
| L0 | Chat, discussion | No tests, no mandatory save |
| L1 | Docs, reports | Read-back checks |
| L2 | Code, configuration | Relevant tests |
| L3 | Skill, hooks, release, deploy | Self-test + memory lint + JSON validation + backup |

## Maintenance and backup

```bash
python3 -I scripts/save-mode-maintenance.py --workspace <workspace> --archive
python3 -I scripts/backup.py --workspace <workspace>
python3 -I scripts/restore.py --source <backup-dir> --workspace <new-workspace>
```

Backups are local AES-256 encrypted `.7z` files by default; nothing is uploaded and the passphrase is stored separately. Each backup bundles a compact skill copy (`skill-bundle/`) restored to `<workspace>/save-mode-skill/` by default (`--skill-dir` supported), so a fresh machine without the skill installed can still run Save Mode immediately. In-archive `START-HERE.md` and `RESTORE.md` explain three continuation paths: bundled skill CLI, workspace hooks only, and pure chat without commands. Custom output directories are supported:

```bash
python3 -I scripts/save-mode --workspace <workspace> backup \
  --out /path/to/backups --passphrase-dir /path/to/private-passphrases
```

`--out` and `--passphrase-dir` must stay outside the trees actually archived (the default `assistant/.hooks/full-backup-passphrases/` directory is explicitly excluded and therefore allowed). On POSIX, restore forces `0600` file permissions (`0700` for executables); on Windows, group/other permissions are governed by NTFS ACLs and only the read-only attribute is set. Target conflicts or copy failures roll back already restored files.

## License

[MIT](LICENSE)
