# Save Mode

Keep your AI assistant's state across sessions.

**Sessions are scratch paper; the workspace is the save file. Swap sessions, keep the state.**

[简体中文](README.md) | English

---

## What it is

Large context windows have hard limits, and automatic summarization is lossy. Long sessions also get more expensive and dilute attention.

Save Mode does not try to make one session infinite. It moves cross-session state into plain files:

- **Rules file** — tells the assistant to read the handoff when resuming work and write back when a stage is done;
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
│   └── reliability.md    # versioned handoffs and optional hooks (Chinese)
├── templates/            # copy-ready skeleton
│   ├── CLAUDE.md
│   ├── assistant/
│   │   ├── HANDOFF.md
│   │   ├── HANDOFF-archive.md
│   │   └── persona.md
│   └── memory/
│       ├── MEMORY.md
│       ├── MEMORY-INDEX.md
│       └── example.md
└── hooks/                # optional automation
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

## Hooks (optional)

For Claude Code, copy the entire `hooks/` directory into your workspace and merge the [example settings](hooks/settings.example.json) into the workspace's `.claude/settings.local.json` or `.claude/settings.json`. The scripts use only the Python 3.10+ standard library (session search also needs SQLite >= 3.34 with FTS5 trigram); concurrent writes require POSIX file locks (Linux, macOS, Android, or WSL; native Windows hooks are not supported—use WSL). Examples use `python3`; substitute `python` if needed. The basic workflow still works without hooks.

- **Read on demand:** startup emits one path, not the handoff body. An explicit request to resume without a confirmed read gets one nonblocking reminder.
- **Versioned saves:** compare the expected revision, back up the previous contents, then atomically replace the handoff under one lock. On conflict, reread and merge before saving again.
- **Hot/cold memory:** keep `MEMORY.md` to always-on rules and current work; move the rest to a non-injected `MEMORY-INDEX.md` and search it on demand.
- **Scoped memory:** search the selected project's index by keyword. Index lint separates structural errors from advisory length and age warnings.
- **Session search:** an optional FTS5 trigram index (SQLite >= 3.34) over Claude JSONL to recover past commands, errors, and decisions, with `--stats` index health and `--any` keyword matching. Off by default.
- **Session previews:** short-lived previews are opt-in; the example does not collect conversation excerpts.
- **Routine maintenance:** one command checks handoff headroom, old store versions, memory lint, index gaps, session index (when enabled), pending previews, and backup age. Optionally archive dated entries with `--archive` or call your own backup script with `--backup`.

See the [setup and usage guide](docs/reliability.md) (Chinese) for save/restore commands, memory scopes, and preview retention. Start a new session to check for a `[Save Mode]` path hint. If your client disables project hooks, you can still read the handoff and run the save command manually. Run `python3 -I hooks/selftest.py` for offline regression tests.

## Maintenance

- Run `python3 -I hooks/save-mode-maintenance.py` for headroom, backups, memory lint, index drift, session index, and previews in one pass;
- Keep the handoff under 120 lines / 12,000 bytes (~12KB); move old entries to the archive;
- Keep each memory-index line to one sentence; keep hot memory under 3000 characters and merge or delete stale entries;
- Without versioned saves, let only one session write the handoff at a time. When using the store, route all handoff writes through it;
- Persona card: append patches only; ask before editing the body.

## License

[MIT](LICENSE)
