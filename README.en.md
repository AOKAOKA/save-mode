# Save Mode

Keep your AI assistant's state across sessions.

**Sessions are scratch paper; the workspace is the save file. Swap sessions, keep the state.**

[简体中文](README.md) | English

---

## What it is

Large context windows have hard limits, and automatic summarization is lossy. Long sessions also get more expensive and dilute attention.

Save Mode does not try to make one session infinite. It moves cross-session state into plain files:

- **Rules file** — tells the assistant to read the handoff at the start and write back when a stage is done;
- **Handoff** — current focus, work in progress, recent decisions, todos, pitfalls, pointers;
- **Memory** — one fact per file, one line per entry in an index;
- **Persona card** — the body belongs to you; the AI may only append patches.

Everything is plain text. No plugin required. Copy the directory to another machine or client and it still works.

## Quick start

```bash
# 1. Copy the template into your workspace
cp -r templates/. /path/to/your/workspace/

# 2. Open CLAUDE.md and adjust the start/end rules

# 3. Start a new session and say "continue"
```

The minimal version only needs `CLAUDE.md` + `assistant/HANDOFF.md`. Full steps: [docs/guide.md](docs/guide.md) (Chinese).

## Structure

```text
save-mode/
├── README.md
├── README.en.md
├── LICENSE
├── docs/
│   ├── guide.md          # full implementation guide (Chinese)
│   └── reliability.md    # reliability upgrade: 7 → 8.5 (Chinese)
├── templates/            # copy-ready skeleton
│   ├── CLAUDE.md
│   ├── assistant/
│   │   ├── HANDOFF.md
│   │   ├── HANDOFF-archive.md
│   │   └── persona.md
│   └── memory/
│       ├── MEMORY.md
│       └── example.md
└── hooks/                # optional automation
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

## Hooks (optional)

`hooks/` contains optional Claude Code session hooks:

| Script | Purpose |
|---|---|
| `handoff-inject.py` | Inject the handoff with a hard 120-line / 12KB cap |
| `memory-index-sync.py` | Add missing memory-index entries; never deletes or rewrites |
| `memory-lint.py` | Lint index/file consistency, duplicates, missing frontmatter, long lines, stale files |
| `protocol-check.py` | Stop hook: block once if the session never read or wrote the handoff |
| `handoff-guard.py` | PostToolUse: record handoff versions and warn when over the limit |
| `session-start-context.py` | Print a one-line notice when unarchived sessions exist |
| `session-end-capture.py` | Capture handoff material at session end (redacted, JSONL) |
| `session-ack.py` | Mark the inbox as processed |

Configure them in `.claude/settings.json`:

```json
{
  "hooks": {
    "SessionStart": [
      {
        "hooks": [
          {
            "type": "command",
            "command": "python3 -I ./hooks/memory-index-sync.py; f=./assistant/HANDOFF.md; [ -f \"$f\" ] && { echo '## Last handoff'; echo; python3 -I ./hooks/handoff-inject.py --file \"$f\"; }",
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

### Verify it actually runs

**Configured is not the same as executed.** Start a new session and ask the assistant: "Did you receive a `## Last handoff` block at the start?" If not, check the settings scope, whether your client disables project config, and whether the command runs manually.

Some Claude Code distributions start with `--setting-sources ""`, which disables user-level and project-level hooks and `CLAUDE.md`. In that case, put "read the handoff at the start" into whatever instruction channel you control; manual reading works just as well.

## Reliability upgrade (7 → 8.5)

If the hooks already run but you worry about the model skipping the handoff, index rot, or silent handoff growth, see [docs/reliability.md](docs/reliability.md) (Chinese). It adds:

- `protocol-check.py` — Stop hook: if the session never read or wrote the handoff, block once;
- `memory-lint.py` — lint missing/unindexed/duplicate entries, missing frontmatter, long lines, stale files;
- `handoff-guard.py` — record every handoff write and warn when it exceeds 120 lines / 12KB.

Run `python -I hooks/selftest.py` to verify these hooks offline.

## Maintenance

- Keep the handoff under 120 lines / 12KB; move old entries to the archive;
- Keep each memory-index line to one sentence; merge or delete stale memories;
- Only one session should write the handoff at a time;
- Persona card: append patches only; ask before editing the body.

## License

[MIT](LICENSE)
