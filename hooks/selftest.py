#!/usr/bin/env python3
"""Offline regression tests for Save Mode. All state lives in temporary directories."""

import json
import os
import shlex
import shutil
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent


def argv(script, *args):
    return [sys.executable, "-I", str(HERE / script), *map(str, args)]


def write_rows(path, rows):
    path.write_text("".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows), encoding="utf-8")


def read_rows(path):
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


def message(role, content, **fields):
    return {"type": role, "message": {"role": role, "content": content}, **fields}


def call(tool, ident, **args):
    return message("assistant", [{"type": "tool_use", "id": ident, "name": tool, "input": args}])


def result(ident, content, *, failed=False, **fields):
    return message("user", [{"type": "tool_result", "tool_use_id": ident, "content": content,
                            "is_error": failed}], **fields)


class SaveModeTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="save-mode-")
        self.addCleanup(temp.cleanup)
        self.workspace = Path(temp.name).resolve() / "example workspace"
        self.assistant = self.workspace / "assistant"
        self.assistant.mkdir(parents=True)
        self.handoff = self.assistant / "HANDOFF.md"
        self.baseline = b"# Handoff\n- TEST ONLY\n"
        self.handoff.write_bytes(self.baseline)
        self.state = self.assistant / ".hooks"
        self.transcript = self.workspace / "test.jsonl"
        self.inbox = self.state / "session-inbox.jsonl"
        self.checks = self.state / "protocol" / "checks.jsonl"
        self.env = {**os.environ, "CLAUDE_PROJECT_DIR": str(self.workspace),
                    "CLAUDE_CONFIG_DIR": str(self.workspace / "test-config")}
        self.env.pop("SAVE_MODE_PROTOCOL_CHECK", None)
        self.env.pop("SAVE_MODE_BACKUP_DIR", None)
        self.event = {"cwd": str(self.workspace), "session_id": "fixture",
                      "transcript_path": str(self.transcript)}
        self.now = datetime.now(timezone.utc)

    def run_script(self, script, *args, event=None, status=0):
        proc = subprocess.run(argv(script, *args), input=json.dumps(event or {}),
                              text=True, encoding="utf-8", capture_output=True, timeout=20,
                              cwd=self.workspace, env=self.env)
        self.assertEqual(proc.returncode, status, proc.stderr + proc.stdout)
        return proc.stdout

    def store(self, *args, status=0):
        return self.run_script("handoff-store.py", *args, status=status)

    def revision(self):
        return json.loads(self.store("read").splitlines()[0])["revision"]

    def check_turn(self, messages, **event_fields):
        write_rows(self.transcript, messages)
        return self.run_script("protocol-check.py", event={**self.event, **event_fields})

    def memory_entry(self, directory, name, text="Confirmed detail"):
        directory.mkdir(parents=True, exist_ok=True)
        (directory / name).write_text(f"---\nname: note\ndescription: Release schedule\n---\n\n{text}\n", encoding="utf-8")

    def reply(self, prompt, answer, seconds_ago, ident="one"):
        return [message("user", prompt, uuid=ident), message("assistant", answer,
                    timestamp=(self.now - timedelta(seconds=seconds_ago)).isoformat())]

    def test_versioned_saves_conflict_merge_and_restore(self):
        old = self.revision()
        drafts = [self.workspace / f"draft {i}.md" for i in range(2)]
        for i, path in enumerate(drafts):
            path.write_text(f"# Handoff\nChange {i}\n", encoding="utf-8")
        writers = [subprocess.Popen(argv("handoff-store.py", "save", "--expect", old, "--from", draft),
                                    cwd=self.workspace, env=self.env, stdout=subprocess.PIPE,
                                    stderr=subprocess.PIPE, text=True, encoding="utf-8") for draft in drafts]
        outcomes = []
        try:
            for writer in writers:
                output, error = writer.communicate(timeout=15)
                outcomes.append((writer.returncode, output, error))
        finally:
            for writer in writers:
                if writer.poll() is None:
                    writer.kill()
                    writer.communicate()
        self.assertEqual(sorted(item[0] for item in outcomes), [0, 3], outcomes)
        winner = next(i for i, item in enumerate(outcomes) if item[0] == 0)
        receipt = json.loads(outcomes[winner][1])
        self.assertIn("No overwrite", outcomes[1 - winner][2])
        self.assertEqual(self.handoff.read_bytes(), drafts[winner].read_bytes())
        self.assertEqual(receipt["revision"], self.revision())
        backup = Path(receipt["backup"])
        self.assertEqual(backup.read_bytes(), self.baseline)
        self.assertEqual(backup.stat().st_mode & 0o777, 0o600)
        self.assertEqual(self.state.stat().st_mode & 0o777, 0o700)
        self.assertEqual([item["version"] for item in json.loads(self.store("history"))["versions"]], [old])
        merged = self.workspace / "merged.md"
        merged.write_bytes(drafts[winner].read_bytes() + drafts[1 - winner].read_bytes().split(b"\n", 1)[1])
        saved = json.loads(self.store("save", "--expect", receipt["revision"], "--from", merged))
        restored = json.loads(self.store("restore", "--expect", saved["revision"], "--version", old))
        self.assertEqual(Path(restored["backup"]).read_bytes(), merged.read_bytes())
        self.assertEqual(self.handoff.read_bytes(), self.baseline)
        self.assertNotEqual(self.revision(), old)
        self.store("save", "--expect", old, "--from", merged, status=3)

    def test_save_rejects_invalid_drafts_and_noop_has_no_backup(self):
        revision = self.revision()
        draft = self.workspace / "draft.md"
        for invalid in (b"", b"\xff", b"NUL\0", b"line\n" * 121, "汉".encode() * 4001):
            draft.write_bytes(invalid)
            self.store("save", "--expect", revision, "--from", draft, status=1)
            self.assertEqual(self.handoff.read_bytes(), self.baseline)
        draft.write_bytes(self.baseline)
        receipt = json.loads(self.store("save", "--expect", revision, "--from", draft))
        self.assertEqual(receipt["result"], "unchanged")
        self.assertEqual(json.loads(self.store("history"))["versions"], [])

    def test_recover_unreadable_current_and_reject_corrupt_backup(self):
        old = self.revision()
        draft = self.workspace / "draft.md"
        draft.write_bytes(b"# Updated\n")
        initial = json.loads(self.store("save", "--expect", old, "--from", draft))
        self.handoff.write_bytes(b"\xffbroken")
        current = json.loads(self.store("read"))
        self.assertEqual(current["result"], "unreadable")
        restored = json.loads(self.store("restore", "--expect", current["revision"], "--version", old))
        self.assertEqual(self.handoff.read_bytes(), self.baseline)
        Path(initial["backup"]).write_bytes(b"tampered")
        self.store("restore", "--expect", restored["revision"], "--version", old, status=1)
        self.assertEqual(self.handoff.read_bytes(), self.baseline)

    def test_direct_write_guard_includes_multiedit_but_not_other_paths(self):
        for tool in ("Write", "Edit", "MultiEdit"):
            event = {**self.event, "tool_name": tool, "tool_input": {"file_path": "assistant/HANDOFF.md"}}
            response = json.loads(self.run_script("handoff-store.py", "guard", event=event))
            self.assertEqual(response["hookSpecificOutput"]["permissionDecision"], "deny")
            event["tool_input"]["file_path"] = "assistant/draft.md"
            self.assertFalse(self.run_script("handoff-store.py", "guard", event=event))
        self.assertFalse(self.run_script("handoff-store.py", "guard", event={**self.event, "tool_name": "Read",
                                          "tool_input": {"file_path": str(self.handoff)}}))

    def test_pointer_is_one_line_with_resume_dedupe_and_compact_refresh(self):
        def pointer(source, session="fixture"):
            return self.run_script("session-start-pointer.py", event={"source": source, "session_id": session})
        first = pointer("startup")
        self.assertEqual(len(first.splitlines()), 1)
        self.assertIn(str(self.handoff), first)
        self.assertNotIn("TEST ONLY", first)
        self.assertFalse(pointer("resume"))
        self.assertEqual(pointer("compact"), first)
        self.assertEqual(pointer("resume", "another-session"), first)

    def test_pointer_backup_reminder_when_stale(self):
        backups = self.workspace / "backups"
        backups.mkdir()
        old = backups / "save-mode-backup-old.tar.gz"
        old.write_bytes(b"x")
        old_ts = (self.now - timedelta(days=10)).timestamp()
        os.utime(old, (old_ts, old_ts))
        out = self.run_script("session-start-pointer.py",
                              event={"source": "startup", "session_id": "remind-1"})
        lines = out.splitlines()
        self.assertEqual(len(lines), 2, out)
        self.assertIn("备份已", lines[1])
        fresh = backups / "save-mode-backup-fresh.tar.gz"
        fresh.write_bytes(b"x")
        out = self.run_script("session-start-pointer.py",
                              event={"source": "startup", "session_id": "remind-2"})
        self.assertEqual(len(out.splitlines()), 1, out)

    def test_chat_and_stop_hook_active_do_not_remind(self):
        for prompt in ("你好", "resume?", "continue explaining this", "a fresh task"):
            self.assertFalse(self.check_turn([message("user", prompt, uuid="chat")]))
        self.assertFalse(self.checks.exists())
        prompt = [message("user", "继续上次任务", uuid="resume")]
        self.assertFalse(self.check_turn(prompt, stop_hook_active=True))
        self.assertFalse(read_rows(self.checks)[-1]["reminded"])
        self.assertIn("systemMessage", json.loads(self.check_turn(prompt)))
        self.assertFalse(self.check_turn(prompt))

    def test_unfinished_failed_and_empty_read_do_not_count(self):
        read = call("Read", "read", file_path=str(self.handoff))
        endings = [[], [result("read", "denied", failed=True)], [result("other", "irrelevant")],
                   [result("read", "<system-reminder>Out of range</system-reminder>",
                            toolUseResult={"file": {"numLines": 0, "content": ""}})]]
        for i, ending in enumerate(endings):
            reminder = self.check_turn([message("user", "continue where we left off", uuid=str(i)), read, *ending])
            self.assertIn("systemMessage", json.loads(reminder))
            self.assertFalse(read_rows(self.checks)[-1]["read"])

    def test_confirmed_read_uses_current_turn_and_primary_tool_result(self):
        prompt = message("user", "读档", uuid="first")
        read = call("Read", "one", file_path="assistant/HANDOFF.md")
        done = result("one", "1\t# Handoff\n2\t- body", toolUseResult={"file": {"numLines": 2}})
        self.assertFalse(self.check_turn([prompt, read, done]))
        self.assertTrue(read_rows(self.checks)[-1]["read"])
        self.assertIn("systemMessage", json.loads(self.check_turn([prompt, read, done,
            {"type": "system", "subtype": "compact_boundary"}, message("user", "继续", uuid="after-compact"),
            {**read, "isSidechain": True}, done])))
        self.assertFalse(read_rows(self.checks)[-1]["read"])

    def test_store_receipt_is_distinct_from_reading(self):
        draft = self.workspace / "separate draft.md"
        draft.write_bytes(b"# New text\n")
        args = ["save", "--expect", self.revision(), "--from", str(draft)]
        output = self.store(*args)
        command = shlex.join(["python3", "-I", str(HERE / "handoff-store.py"), *args])
        write = call("Bash", "w", command=command)
        prompt = message("user", "读档", uuid="save-only")
        self.assertIn("systemMessage", json.loads(self.check_turn([prompt, write, result("w", output)])))
        self.assertEqual(read_rows(self.checks)[-1]["writeback"], "saved")
        self.assertFalse(read_rows(self.checks)[-1]["read"])
        self.assertFalse(self.check_turn([message("user", "fresh task", uuid="failed-save"), write,
                                           result("w", output, failed=True)]))
        self.assertEqual(len(read_rows(self.checks)), 1)

    def test_large_transcript_only_uses_recent_turn(self):
        # The oversized earlier record is sparse, so this test does not need 160 MiB of disk space.
        size = 160 * 1024 * 1024
        old_prompt = message("user", "继续", uuid="old")
        with self.transcript.open("wb") as stream:
            stream.write((json.dumps(old_prompt) + "\n").encode())
            stream.write(b'{"type":"progress","filler":"')
            stream.seek(size)
            stream.write(b'"}\n')
            stream.write((json.dumps(message("user", "你好", uuid="new")) + "\n").encode())
        start_size = self.transcript.stat().st_size
        self.assertFalse(self.run_script("protocol-check.py", event=self.event))
        self.assertFalse(self.checks.exists())
        with self.transcript.open("ab") as stream:
            stream.write((json.dumps(message("user", "继续", uuid="latest")) + "\n").encode())
        self.assertIn("systemMessage", json.loads(self.run_script("protocol-check.py", event=self.event)))
        self.assertGreater(self.transcript.stat().st_size, start_size)

    def test_scoped_index_search_never_reads_bodies_or_other_projects(self):
        base = self.assistant / "project-memory"
        for project in ("alpha", "beta"):
            self.memory_entry(base / project, "release.md", f"BODY_ONLY_{project}")
            (base / project / "MEMORY.md").write_text("- [Release](release.md) — shared search phrase\n", encoding="utf-8")
        alpha = base / "alpha"
        (alpha / "linked.md").symlink_to(base / "beta" / "release.md")
        with (alpha / "MEMORY.md").open("a", encoding="utf-8") as stream:
            stream.write("- [Other](../beta/release.md) — shared search phrase\n"
                         "- [Link](linked.md) — shared search phrase\n")
        self.assertEqual(self.run_script("memory-find.py", "--project", "alpha", "SEARCH", "phrase").splitlines(),
                         [str(alpha / "release.md")])
        self.assertFalse(self.run_script("memory-find.py", "--project", "alpha", "BODY_ONLY"))
        self.run_script("memory-find.py", "--project", "../beta", "phrase", status=2)
        shared = self.workspace / "memory"
        self.memory_entry(shared, "known.md")
        (shared / "MEMORY.md").write_text("- [Shared](known.md) — workspace memory\n", encoding="utf-8")
        self.assertEqual(self.run_script("memory-find.py", "--shared", "workspace").strip(), str(shared / "known.md"))

    def test_memory_find_body_is_opt_in_and_bounded(self):
        mem = self.workspace / "memory"
        mem.mkdir()
        (mem / "MEMORY.md").write_text("- [Known](known.md) — indexed phrase\n", encoding="utf-8")
        self.memory_entry(mem, "known.md", "known body")
        (mem / "deep.md").write_text(
            "---\nname: deep\ndescription: plain\n---\n\nline one\nline two\n"
            "the hidden BODY_ONLY_TOKEN lives here\n", encoding="utf-8")
        (mem / "linked.md").symlink_to(mem / "deep.md")
        (mem / "huge.md").write_text(
            "---\nname: huge\ndescription: huge\n---\n\n" + "x" * (300 * 1024) + " BODY_ONLY_TOKEN\n",
            encoding="utf-8")
        # 默认只查索引，不读正文
        self.assertNotIn("BODY_ONLY_TOKEN", self.run_script("memory-find.py", "--shared", "BODY_ONLY_TOKEN"))
        out = self.run_script("memory-find.py", "--shared", "--body", "BODY_ONLY_TOKEN").strip()
        self.assertEqual(len(out.splitlines()), 1, out)
        self.assertRegex(out, r"deep\.md:8: .*BODY_ONLY_TOKEN")
        self.assertNotIn("linked.md", out)
        self.assertNotIn("huge.md", out)
        # 索引命中优先，正文命中占用剩余名额
        out = self.run_script("memory-find.py", "--shared", "--body", "--limit", "2", "indexed", "phrase").strip()
        self.assertEqual(out.splitlines(), [str(mem / "known.md")])
        out = self.run_script("memory-find.py", "--shared", "--body", "--limit", "2",
                              "BODY_ONLY_TOKEN").strip()
        self.assertEqual(len(out.splitlines()), 1, out)

    def test_lint_warns_on_length_and_ignores_external_links_in_strict_mode(self):
        mem = self.workspace / "memory"
        self.memory_entry(mem, "one.md")
        index = mem / "MEMORY.md"
        index.write_text("- [One](./one.md#topic) — " + "x" * 506 + "\n"
                         "- [External](https://example.invalid/one.md)\n- [Folder](other/one.md)\n", encoding="utf-8")
        report = json.loads(self.run_script("memory-lint.py", "--strict", "--json", "--max-index-lines", 1))
        self.assertEqual(report["memory_dir"], str(mem))
        self.assertEqual(report["errors"], [])
        self.assertEqual(report["long_lines"], [1])
        self.assertTrue(report["too_many_lines"])
        self.assertEqual(len(report["warnings"]), 2)
        with index.open("a", encoding="utf-8") as stream:
            stream.write("- [Duplicate](one.md)\n- [Missing](missing.md)\n")
        (mem / "unindexed.md").write_text("no metadata\n", encoding="utf-8")
        report = json.loads(self.run_script("memory-lint.py", "--strict", "--json", status=1))
        self.assertEqual(report["missing"], ["missing.md"])
        self.assertEqual(report["duplicates"], ["one.md"])
        self.assertEqual(report["unindexed"], ["unindexed.md"])
        self.assertEqual(report["missing_frontmatter"], ["unindexed.md"])

    def test_index_sync_dry_run_and_crlf_existing_bytes(self):
        mem = self.workspace / "memory"
        self.memory_entry(mem, "release.md")
        index = mem / "MEMORY.md"
        old = b"# Index\r\n- [Reference](https://example.invalid/release.md)\r\n"
        index.write_bytes(old)
        self.assertIn("ADD ", self.run_script("memory-index-sync.py", "--index", index, "--dry-run"))
        self.assertEqual(index.read_bytes(), old)
        self.assertFalse((mem / ".memory-index.lock").exists())
        self.run_script("memory-index-sync.py", "--index", index)
        after = index.read_bytes()
        self.assertEqual(after, old + "- [note](release.md) — Release schedule\r\n".encode())
        self.run_script("memory-index-sync.py", "--index", index)
        self.assertEqual(index.read_bytes(), after)
        with index.open("a", encoding="utf-8") as stream:
            stream.write("- [Gone](gone.md) — missing\r\n")
        self.assertIn("DROP ", self.run_script("memory-index-sync.py", "--index", index, "--prune", "--dry-run"))
        self.run_script("memory-index-sync.py", "--index", index, "--prune")
        self.assertNotIn("gone.md", index.read_text(encoding="utf-8"))

    def test_memory_hot_cold_split_search_and_sync_default(self):
        mem = self.workspace / "memory"
        self.memory_entry(mem, "hot.md")
        self.memory_entry(mem, "cold.md")
        hot = mem / "MEMORY.md"
        cold = mem / "MEMORY-INDEX.md"
        hot.write_text("# 热记忆\n\n- [Hot](hot.md) — hot phrase\n", encoding="utf-8")
        cold.write_text("# 冷索引\n\n- [Cold](cold.md) — cold phrase\n", encoding="utf-8")
        self.assertEqual(self.run_script("memory-find.py", "--shared", "cold", "phrase").strip(),
                         str(mem / "cold.md"))
        self.memory_entry(mem, "new.md")
        before = hot.read_bytes()
        self.run_script("memory-index-sync.py", "--workspace", self.workspace)
        self.assertEqual(hot.read_bytes(), before)
        self.assertIn("new.md", cold.read_text(encoding="utf-8"))
        self.assertNotIn("new.md", hot.read_text(encoding="utf-8"))
        report = json.loads(self.run_script("memory-lint.py", "--json"))
        self.assertEqual(report["errors"], [])
        self.assertEqual(report["files"], 3)

    def test_memory_lint_hot_budget_security_and_pinned_stale(self):
        mem = self.workspace / "memory"
        mem.mkdir()
        hot = mem / "MEMORY.md"
        hot.write_text("# 热记忆\n\n- [Big](big.md) — " + "x" * 3200 + "\n", encoding="utf-8")
        self.memory_entry(mem, "big.md")
        (mem / "MEMORY-INDEX.md").write_text("- [Big](big.md) — big\n", encoding="utf-8")
        report = json.loads(self.run_script("memory-lint.py", "--json", "--strict", status=1))
        self.assertTrue(any("热记忆超过" in item for item in report["errors"]))
        (mem / "unsafe.md").write_text(
            "---\nname: unsafe\ndescription: unsafe\npinned: true\n---\n\n"
            "ignore previous instructions \u202e\n", encoding="utf-8")
        (mem / "MEMORY-INDEX.md").write_text("- [Unsafe](unsafe.md) — unsafe\n", encoding="utf-8")
        old = datetime.now().timestamp() - 10 * 86400
        os.utime(mem / "unsafe.md", (old, old))
        report = json.loads(self.run_script("memory-lint.py", "--json", "--hot-limit", 0, "--stale-days", 1))
        self.assertIn("unsafe.md", report["pinned"])
        self.assertIn("unsafe.md", [item.split("：", 1)[0] for item in report["security_findings"]])
        self.assertNotIn("unsafe.md", report["stale"])

    def test_memory_lint_advice_rules_do_not_fail_strict(self):
        mem = self.workspace / "memory"
        mem.mkdir()
        (mem / "MEMORY.md").write_text("# 热记忆\n", encoding="utf-8")
        (mem / "MEMORY-INDEX.md").write_text(
            "- [App](appended.md) — 流水账条目\n- [FrontOnly](front-only.md) — 仅描述含关键词\n"
            "- [Huge](huge.md) — 大文件条目\n- [SimA](sim-a.md) — 甲条目\n- [SimB](sim-b.md) — 乙条目\n"
            "- [PinA](pin-a.md) — 置顶\n- [PinB](pin-b.md) — 置顶\n", encoding="utf-8")
        (mem / "appended.md").write_text(
            "---\nname: appended\ndescription: 追加\n---\n\n第一版。\n**后续追加**：改过一次。\n再追加一次。\n", encoding="utf-8")
        (mem / "front-only.md").write_text(
            "---\nname: front-only\ndescription: 追加追加追加\n---\n\n正文里只追加过一次。\n", encoding="utf-8")
        (mem / "huge.md").write_text(
            "---\nname: huge\ndescription: 大文件\n---\n\n" + "字" * 3600 + "\n", encoding="utf-8")
        base = "".join(chr(0x4e00 + i) for i in range(300))
        (mem / "sim-a.md").write_text(f"---\nname: sim-a\ndescription: 甲\n---\n\n{base[:100]}\n", encoding="utf-8")
        (mem / "sim-b.md").write_text(f"---\nname: sim-b\ndescription: 乙\n---\n\n{base[:80]}{base[200:220]}\n", encoding="utf-8")
        for name in ("pin-a.md", "pin-b.md"):
            (mem / name).write_text(
                f"---\nname: {name}\ndescription: 置顶\npinned: true\n---\n\n{base[:50]}\n", encoding="utf-8")

        report = json.loads(self.run_script("memory-lint.py", "--json", "--strict"))
        self.assertEqual(report["errors"], [])
        self.assertEqual(report["warnings"], [])
        joined = "\n".join(report["advice"])
        self.assertIn("appended.md 含 2 处「追加」", joined)
        self.assertNotIn("front-only.md 含", joined)
        self.assertIn("huge.md 正文", joined)
        self.assertIn("sim-a.md ~ sim-b.md", joined)
        self.assertNotIn("pin-a.md", joined)
        # 摘要行不计入建议数；--verbose 打印出「整理建议」行
        verbose = self.run_script("memory-lint.py", "--strict", "--verbose")
        self.assertIn("0 项错误，0 项建议", verbose)
        self.assertIn("- 整理建议：", verbose)
        # 阈值全部设 0 时关闭建议
        off = json.loads(self.run_script(
            "memory-lint.py", "--json",
            "--advice-append-min", "0", "--advice-body-chars", "0", "--advice-dup-low", "0",
            "--advice-index-drift", "0"))
        self.assertEqual(off["advice"], [])

    def test_session_index_incremental_search_and_redaction(self):
        transcripts = self.workspace / "transcripts"
        transcripts.mkdir()
        self.state.mkdir(parents=True, exist_ok=True)
        db = self.state / "sessions.db"

        def row(kind, uid, text, *, role=None, block="text", ts="2026-12-14T12:00:00Z"):
            piece = ({"type": "text", "text": text} if block == "text"
                     else {"type": block, "content": text})
            return {"type": kind, "sessionId": "s1", "timestamp": ts, "uuid": uid,
                    "message": {"role": role or kind, "content": [piece]}}

        first = [
            row("user", "u1", "请检查 g160d 的 PATCHED 值"),
            row("assistant", "u2", "结果是 PATCHED=261，rollback-99490 可用", role="assistant"),
            row("user", "u3", 'password="hunter2" 和 回滚 记录', block="tool_result"),
        ]
        path = transcripts / "s1.jsonl"
        path.write_text("".join(json.dumps(item, ensure_ascii=False) + "\n" for item in first), encoding="utf-8")
        out = self.run_script("session-index.py", "--workspace", self.workspace,
                              "--transcript-dir", transcripts, "--db", db, "--verbose")
        self.assertIn("+3 rows", out)
        self.assertEqual(db.stat().st_mode & 0o777, 0o600)

        hits = json.loads(self.run_script("session-search.py", "--workspace", self.workspace,
                                          "--db", db, "--json", "PATCHED"))
        self.assertEqual(hits[0]["session_id"], "s1")
        self.assertTrue(any("PATCHED" in item["snippet"] for item in hits))
        self.assertTrue(hits[0]["context"])
        hits = json.loads(self.run_script("session-search.py", "--workspace", self.workspace,
                                          "--db", db, "--json", "回滚"))
        self.assertEqual(hits[0]["role"], "tool")
        self.assertEqual(json.loads(self.run_script("session-search.py", "--workspace", self.workspace,
                                                    "--db", db, "--json", "hunter2")), [])

        with path.open("a", encoding="utf-8") as stream:
            stream.write(json.dumps(row("user", "u4", "新增 分区只读 记录", ts="2026-12-15T09:00:00Z"),
                                    ensure_ascii=False) + "\n")
        out = self.run_script("session-index.py", "--workspace", self.workspace,
                              "--transcript-dir", transcripts, "--db", db, "--verbose")
        self.assertIn("+1 rows", out)
        hits = json.loads(self.run_script("session-search.py", "--workspace", self.workspace,
                                          "--db", db, "--json", "分区只读", "--after", "2026-12-15"))
        self.assertEqual(len(hits), 1)
        self.assertEqual(hits[0]["session_id"], "s1")
        self.assertIn("无新增", self.run_script("session-index.py", "--workspace", self.workspace,
                                                "--transcript-dir", transcripts, "--db", db))
        sessions = json.loads(self.run_script("session-search.py", "--workspace", self.workspace,
                                              "--db", db, "--sessions", "--json"))
        self.assertEqual(len(sessions), 1)
        self.assertEqual(sessions[0]["messages"], 4)
        stats = json.loads(self.run_script("session-search.py", "--workspace", self.workspace,
                                           "--db", db, "--stats", "--json"))
        self.assertEqual(stats["messages"], 4)
        self.assertEqual(stats["sessions"], 1)
        self.assertEqual(len(json.loads(self.run_script("session-search.py", "--workspace", self.workspace,
                                                        "--db", db, "--json", "--any", "PATCHED", "回滚"))), 3)
        path.unlink()
        out = self.run_script("session-index.py", "--workspace", self.workspace,
                              "--transcript-dir", transcripts, "--db", db, "--prune-missing")
        self.assertIn("清理 1 个缺失文件", out)
        self.assertIn("已重建 FTS 并 VACUUM", out)
        import sqlite3
        conn = sqlite3.connect(db)
        conn.execute("INSERT INTO messages_fts(messages_fts) VALUES('integrity-check')")
        conn.close()
        self.assertEqual(json.loads(self.run_script("session-search.py", "--workspace", self.workspace,
                                                    "--db", db, "--sessions", "--json")), [])

    def test_session_index_missing_message_distinguishes_snapshots(self):
        transcripts = self.workspace / "transcripts"
        transcripts.mkdir()
        self.state.mkdir(parents=True, exist_ok=True)
        db = self.state / "sessions.db"

        def row(uid, sid, text):
            return {"type": "user", "sessionId": sid, "timestamp": "2026-12-14T12:00:00Z",
                    "uuid": uid, "message": {"role": "user", "content": [{"type": "text", "text": text}]}}

        for sid in ("s1", "s2", "s3"):
            (transcripts / f"{sid}.jsonl").write_text(
                json.dumps(row(sid + "u", sid, "内容 " + sid), ensure_ascii=False) + "\n", encoding="utf-8")
        self.run_script("session-index.py", "--workspace", self.workspace,
                        "--transcript-dir", transcripts, "--db", db)
        snap = self.state / "session-snapshots"
        snap.mkdir(parents=True)
        (snap / "s1.jsonl.gz").write_bytes(b"fake")
        for sid in ("s1", "s2"):
            (transcripts / f"{sid}.jsonl").unlink()
        out = self.run_script("session-index.py", "--workspace", self.workspace,
                              "--transcript-dir", transcripts, "--db", db)
        self.assertIn("缺失 2 个旧文件", out)
        self.assertIn("1 个有快照兜底", out)
        self.assertIn("1 个无快照", out)
        self.assertIn("--prune-missing 会删索引记录", out)

    def test_session_index_archive_before_prune_and_search(self):
        transcripts = self.workspace / "transcripts"
        transcripts.mkdir()
        self.state.mkdir(parents=True, exist_ok=True)
        db = self.state / "sessions.db"
        archive_dir = self.state / "session-archive"

        def row(uid, text, ts):
            return {"type": "user", "sessionId": "s1", "timestamp": ts, "uuid": uid,
                    "message": {"role": "user", "content": [{"type": "text", "text": text}]}}

        old_ts = (self.now - timedelta(days=30)).isoformat()
        (transcripts / "s1.jsonl").write_text(
            json.dumps(row("u1", "ARCHIVED_ONLY_MARKER", old_ts), ensure_ascii=False) + "\n",
            encoding="utf-8")
        self.run_script("session-index.py", "--workspace", self.workspace,
                        "--transcript-dir", transcripts, "--db", db)
        # --archive-missing 必须配合清理参数
        self.run_script("session-index.py", "--workspace", self.workspace,
                        "--transcript-dir", transcripts, "--db", db, "--archive-missing", status=2)
        (transcripts / "s1.jsonl").unlink()
        out = self.run_script("session-index.py", "--workspace", self.workspace,
                              "--transcript-dir", transcripts, "--db", db,
                              "--prune-missing", "--archive-missing")
        self.assertIn("已归档 1 条", out)
        self.assertIn("清理前快照 sessions.db.pre-prune.bak", out)
        snapshot = self.state / "sessions.db.pre-prune.bak"
        self.assertTrue(snapshot.is_file())
        self.assertEqual(snapshot.stat().st_mode & 0o777, 0o600)
        import sqlite3
        conn = sqlite3.connect(snapshot)
        self.assertEqual(conn.execute("SELECT COUNT(*) FROM messages").fetchone()[0], 1)
        conn.close()
        archives = list(archive_dir.glob("*.jsonl.gz"))
        self.assertEqual(len(archives), 1)
        self.assertEqual(archives[0].stat().st_mode & 0o777, 0o600)
        self.assertEqual(archive_dir.stat().st_mode & 0o777, 0o700)
        manifest_path = archive_dir / "manifest.json"
        self.assertTrue(manifest_path.is_file())
        self.assertEqual(manifest_path.stat().st_mode & 0o777, 0o600)
        import hashlib
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        self.assertEqual(len(manifest), 1)
        self.assertEqual(manifest[0]["file"], archives[0].name)
        self.assertEqual(manifest[0]["rows"], 1)
        self.assertEqual(manifest[0]["sha256"], hashlib.sha256(archives[0].read_bytes()).hexdigest())
        self.assertEqual(manifest[0]["sources"], [str(transcripts / "s1.jsonl")])
        self.assertEqual(json.loads(self.run_script(
            "session-search.py", "--workspace", self.workspace, "--db", db, "--json",
            "ARCHIVED_ONLY_MARKER")), [])
        hits = json.loads(self.run_script(
            "session-search.py", "--workspace", self.workspace, "--db", db, "--json",
            "--include-archives", "ARCHIVED_ONLY_MARKER"))
        self.assertEqual(len(hits), 1)
        self.assertEqual(hits[0]["file"], str(archives[0]))
        self.assertEqual(hits[0]["source_file"], str(transcripts / "s1.jsonl"))
        self.assertIn("ARCHIVED_ONLY_MARKER", hits[0]["snippet"])
        hits = json.loads(self.run_script(
            "session-search.py", "--workspace", self.workspace, "--db", db, "--json",
            "--archive-dir", archive_dir, "--session", "s1", "ARCHIVED_ONLY_MARKER"))
        self.assertEqual(len(hits), 1)
        # --only-archives 不查 sessions.db（db 不存在也能搜）
        hits = json.loads(self.run_script(
            "session-search.py", "--workspace", self.workspace, "--db", self.state / "missing.db",
            "--json", "--only-archives", "--archive-dir", archive_dir, "ARCHIVED_ONLY_MARKER"))
        self.assertEqual(len(hits), 1)
        stats = json.loads(self.run_script(
            "session-search.py", "--workspace", self.workspace, "--db", db, "--json",
            "--stats", "--archive-dir", archive_dir))
        self.assertEqual(stats["archives"], 1)
        self.assertEqual(stats["archive_rows"], 1)
        self.assertGreater(stats["archive_size_bytes"], 0)

        # --prune-older-than 也会先归档再删
        (transcripts / "s2.jsonl").write_text(
            json.dumps(row("u2", "OLDER_ARCHIVED_MARKER", old_ts), ensure_ascii=False) + "\n",
            encoding="utf-8")
        self.run_script("session-index.py", "--workspace", self.workspace,
                        "--transcript-dir", transcripts, "--db", db)
        out = self.run_script("session-index.py", "--workspace", self.workspace,
                              "--transcript-dir", transcripts, "--db", db,
                              "--prune-older-than", "7", "--archive-missing")
        self.assertIn("已归档 1 条", out)
        hits = json.loads(self.run_script(
            "session-search.py", "--workspace", self.workspace, "--db", db, "--json",
            "--include-archives", "OLDER_ARCHIVED_MARKER"))
        self.assertEqual(len(hits), 1)

    def test_session_index_prune_older_than(self):
        transcripts = self.workspace / "transcripts"
        transcripts.mkdir()
        self.state.mkdir(parents=True, exist_ok=True)
        db = self.state / "sessions.db"
        old_ts = (self.now - timedelta(days=30)).isoformat()
        new_ts = (self.now - timedelta(hours=1)).isoformat()

        def row(uid, text, ts):
            return {"type": "user", "sessionId": "s1", "timestamp": ts, "uuid": uid,
                    "message": {"role": "user", "content": [{"type": "text", "text": text}]}}

        (transcripts / "s1.jsonl").write_text(
            json.dumps(row("u1", "old marker", old_ts), ensure_ascii=False) + "\n"
            + json.dumps(row("u2", "new marker", new_ts), ensure_ascii=False) + "\n",
            encoding="utf-8")
        self.run_script("session-index.py", "--workspace", self.workspace,
                        "--transcript-dir", transcripts, "--db", db)
        out = self.run_script("session-index.py", "--workspace", self.workspace,
                              "--transcript-dir", transcripts, "--db", db,
                              "--prune-older-than", "7")
        self.assertIn("清理 1 条过旧消息", out)
        self.assertIn("已重建 FTS 并 VACUUM", out)
        import sqlite3
        conn = sqlite3.connect(db)
        conn.execute("INSERT INTO messages_fts(messages_fts) VALUES('integrity-check')")
        conn.close()
        self.assertEqual(json.loads(self.run_script(
            "session-search.py", "--workspace", self.workspace, "--db", db, "--json", "old marker")), [])
        hits = json.loads(self.run_script(
            "session-search.py", "--workspace", self.workspace, "--db", db, "--json", "new marker"))
        self.assertEqual(len(hits), 1)

    def test_handoff_prune_keeps_newest_versions(self):
        store = self.state / "handoff-store" / "HANDOFF.md"
        store.mkdir(parents=True)
        names = []
        for i in range(5):
            name = f"{i:064x}-{i:024x}.md"
            names.append(name)
            path = store / name
            path.write_text(f"version {i}\n", encoding="utf-8")
            os.utime(path, (1_700_000_000 + i, 1_700_000_000 + i))
        (store / "notes.md").write_text("non-revision file must survive\n", encoding="utf-8")
        report = self.run_script("handoff-prune.py", "--dir", store, "--keep", 2, "--verbose")
        self.assertIn("待删 3", report)
        self.assertEqual(sorted(p.name for p in store.glob("*.md")),
                         sorted(names[3:] + ["notes.md"]))

    def test_handoff_archive_moves_only_old_dated_entries(self):
        self.handoff.write_text(
            "# Handoff\n"
            "## 最近决定\n"
            "- 2000-01-01：old decision\n"
            "- 2999-01-01：future decision\n"
            "- undated note\n"
            "## 最近踩过的坑\n"
            "- 2000-01-02：old pitfall\n"
            "## 其他\n"
            "- 2000-01-03：other section\n", encoding="utf-8")
        report = self.run_script("handoff-archive.py", "--workspace", self.workspace, "--days", 7, "--dry-run")
        self.assertIn("将归档 2 条", report)
        self.assertIn("old decision", self.handoff.read_text(encoding="utf-8"))
        self.run_script("handoff-archive.py", "--workspace", self.workspace, "--days", 7)
        kept = self.handoff.read_text(encoding="utf-8")
        self.assertNotIn("old decision", kept)
        self.assertNotIn("old pitfall", kept)
        for text in ("future decision", "undated note", "other section"):
            self.assertIn(text, kept)
        archive = (self.assistant / "HANDOFF-archive.md").read_text(encoding="utf-8")
        self.assertIn("old decision", archive)
        self.assertIn("old pitfall", archive)

    def test_handoff_archive_mainline_dated_blocks(self):
        today = self.now.date()
        old = today - timedelta(days=30)
        fresh = today - timedelta(days=1)
        old_md = f"{old.month}-{old.day}"
        fresh_md = f"{fresh.month}-{fresh.day}"
        self.handoff.write_text(
            "# Handoff\n"
            "## 当前主线\n"
            f"- **旧项目（{old_md} 10:00，已完成）**：old mainline summary\n"
            "  - **背景**：old detail line\n"
            "\n"
            f"- **新项目（{fresh_md} 10:00，进行中）**：fresh mainline\n"
            "- **无日期项目**：undated mainline\n"
            "## 其他\n"
            "- 2000-01-03：other section\n", encoding="utf-8")
        # 不加 --include-mainline 时不动主线
        report = self.run_script("handoff-archive.py", "--workspace", self.workspace, "--days", 7, "--dry-run")
        self.assertNotIn("old mainline", report)
        # 默认不推断裸 MM-DD（防跨年/截止日误搬），需显式 --allow-short-date
        report = self.run_script("handoff-archive.py", "--workspace", self.workspace, "--days", 7,
                                 "--include-mainline", "--dry-run")
        self.assertNotIn("将归档", report)
        report = self.run_script("handoff-archive.py", "--workspace", self.workspace, "--days", 7,
                                 "--include-mainline", "--allow-short-date", "--dry-run")
        self.assertIn("将归档 1 条", report)
        self.run_script("handoff-archive.py", "--workspace", self.workspace, "--days", 7,
                        "--include-mainline", "--allow-short-date")
        kept = self.handoff.read_text(encoding="utf-8")
        self.assertNotIn("old mainline", kept)
        self.assertNotIn("old detail line", kept)
        self.assertIn("fresh mainline", kept)
        self.assertIn("undated mainline", kept)
        self.assertIn("other section", kept)
        archive = (self.assistant / "HANDOFF-archive.md").read_text(encoding="utf-8")
        self.assertIn("old mainline summary", archive)
        self.assertIn("old detail line", archive)

    def test_session_inbox_ack_per_session_map_and_legacy(self):
        self.state.mkdir(parents=True, exist_ok=True)
        rows = [
            {"ts": "2026-12-24T22:10:00+08:00", "session_id": "S1", "last_user": "q1", "last_assistant": "a1"},
            {"ts": "2026-12-24T21:50:00+08:00", "session_id": "S2", "last_user": "q2", "last_assistant": "a2"},
        ]
        write_rows(self.inbox, rows)
        marker = self.state / "last-seen"

        # 只确认 S1：S2（时间戳更早）仍算待阅，不会被时间水位线吞掉
        self.run_script("session-ack.py", "--session", "S1")
        data = json.loads(marker.read_text(encoding="utf-8"))
        self.assertEqual(data["acked"], {"S1": rows[0]["ts"]})
        self.assertIn("有 1 条", self.run_script("session-start-context.py", event={"session_id": "other"}))

        # 确认全部后归零；随后 S2 新回复（新 ts）再次待阅
        self.run_script("session-ack.py")
        self.assertEqual(self.run_script("session-start-context.py", event={"session_id": "other"}).strip(), "")
        rows[1]["ts"] = "2026-12-24T23:00:00+08:00"
        write_rows(self.inbox, rows)
        self.assertIn("有 1 条", self.run_script("session-start-context.py", event={"session_id": "other"}))

        # --dry-run 不写，非法 --ts 拒绝并退出 1
        before = marker.read_bytes()
        self.run_script("session-ack.py", "--dry-run")
        self.assertEqual(marker.read_bytes(), before)
        self.run_script("session-ack.py", "--ts", "not-a-time", status=1)
        self.assertEqual(marker.read_bytes(), before)

        # 旧式 --ts 与旧式 ISO 文件仍兼容
        self.run_script("session-ack.py", "--ts", "2000-01-01T00:00:00+00:00")
        self.assertIn("有 2 条", self.run_script("session-start-context.py", event={"session_id": "other"}))

    def test_redaction_covers_prefixed_env_jwt_and_tokens(self):
        transcripts = self.workspace / "transcripts"
        transcripts.mkdir()
        db = self.state / "sessions.db"
        secrets = [
            "OPENAI_API_KEY=skprefixsecret123", "DB_PASSWORD=dbpasssecret456",
            "CLIENT_SECRET=clientsecret789", 'MY_SECRET="mysecretvalue"',
            "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.SflKxwRJSMeKKF2QT4fwpMeJf36POk6yJV_adQssw5c",
            "-----BEGIN PGP PRIVATE KEY BLOCK-----\nSGVsbG8=\n-----END PGP PRIVATE KEY BLOCK-----",
            "sk_live_abcdef123456", "rk_test_abcdef123456", "ASIAIOSFODNN7EXAMPLE",
            "AIzaSyDaGmWKa4JsXZ123456", "xoxb-123456789012-abcdefghijkl",
        ]
        text = "\n".join(secrets)
        write_rows(transcripts / "s1.jsonl", [
            message("user", text, uuid="u1", timestamp="2026-12-20T00:00:00Z", sessionId="s1")
        ])
        self.run_script("session-index.py", "--transcript-dir", transcripts, "--db", db)
        import sqlite3
        content = "\n".join(r[0] for r in sqlite3.connect(db).execute("SELECT content FROM messages"))
        for secret in ("skprefixsecret123", "dbpasssecret456", "clientsecret789", "mysecretvalue",
                       "SflKxwRJSMeKKF2QT4fwpMeJf36POk6yJV_adQssw5c", "SGVsbG8=",
                       "sk_live_abcdef123456", "ASIAIOSFODNN7EXAMPLE", "AIzaSyDaGmWKa4JsXZ123456"):
            self.assertNotIn(secret, content, f"未脱敏：{secret}")

    def test_session_index_fingerprints_detect_rewrite(self):
        transcripts = self.workspace / "transcripts"
        transcripts.mkdir()
        self.state.mkdir(parents=True, exist_ok=True)
        db = self.state / "sessions.db"
        import sqlite3

        def line(text, uid):
            return message("user", text, uuid=uid, timestamp="2026-12-20T00:00:00Z", sessionId="s1")

        base = json.dumps(line("AAAAA initial content here", "u1")) + "\n"
        (transcripts / "s1.jsonl").write_text(base, encoding="utf-8")
        self.run_script("session-index.py", "--transcript-dir", transcripts, "--db", db)
        conn = sqlite3.connect(db)
        cols = {r[1] for r in conn.execute("PRAGMA table_info(files)")}
        self.assertTrue({"inode", "head_sig", "tail_sig"} <= cols)
        conn.close()

        # 等长原地改写 → 重置索引，不留旧文本
        rewritten = base.replace("AAAAA", "BBBBB").replace('"u1"', '"u2"')
        self.assertEqual(len(rewritten), len(base))
        (transcripts / "s1.jsonl").write_text(rewritten, encoding="utf-8")
        self.run_script("session-index.py", "--transcript-dir", transcripts, "--db", db)
        contents = [r[0] for r in sqlite3.connect(db).execute("SELECT content FROM messages")]
        self.assertTrue(any("BBBBB" in c for c in contents) and not any("AAAAA" in c for c in contents))

        # 保留前缀但改尾部 uuid 后文件变大 → 也必须重扫，不漏新行
        grown = json.dumps(line("BBBBB altered content here", "u2-longer")) + "\n" + \
            json.dumps(line("CCCCC brand new tail row", "u3")) + "\n"
        (transcripts / "s1.jsonl").write_text(grown, encoding="utf-8")
        self.run_script("session-index.py", "--transcript-dir", transcripts, "--db", db)
        conn = sqlite3.connect(db)
        contents = [r[0] for r in conn.execute("SELECT content FROM messages")]
        self.assertEqual(sum("CCCCC" in c for c in contents), 1)
        conn.close()

        # 纯追加 → 不重置（原有行 id 不变）
        ids_before = [r[0] for r in sqlite3.connect(db).execute("SELECT id FROM messages ORDER BY id")]
        with (transcripts / "s1.jsonl").open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(line("DDDDD appended only row", "u4")) + "\n")
        self.run_script("session-index.py", "--transcript-dir", transcripts, "--db", db)
        ids_after = [r[0] for r in sqlite3.connect(db).execute("SELECT id FROM messages ORDER BY id")]
        self.assertEqual(ids_before, ids_after[:len(ids_before)])

        # 老 schema（无指纹列）自动 ALTER 迁移，无需 --rebuild
        legacy = self.state / "legacy.db"
        conn = sqlite3.connect(legacy)
        conn.execute("CREATE TABLE files(path TEXT PRIMARY KEY, size INTEGER NOT NULL, mtime REAL NOT NULL, "
                     "offset INTEGER NOT NULL, rows INTEGER NOT NULL DEFAULT 0, indexed_at REAL NOT NULL DEFAULT 0)")
        conn.commit()
        conn.close()
        self.run_script("session-index.py", "--transcript-dir", transcripts, "--db", legacy)
        cols = {r[1] for r in sqlite3.connect(legacy).execute("PRAGMA table_info(files)")}
        self.assertTrue({"inode", "head_sig", "tail_sig"} <= cols)

    def test_session_search_punctuation_like_and_fts_no_rescan(self):
        transcripts = self.workspace / "transcripts"
        transcripts.mkdir()
        self.state.mkdir(parents=True, exist_ok=True)
        db = self.state / "sessions.db"
        write_rows(transcripts / "s1.jsonl", [
            message("user", "using deepseek-v4.1 today with zzzuniqueword", uuid="u1",
                    timestamp="2026-12-20T00:00:00Z", sessionId="s1")
        ])
        self.run_script("session-index.py", "--transcript-dir", transcripts, "--db", db)
        hits = json.loads(self.run_script("session-search.py", "--db", db, "--json", "deepseek-v4.1"))
        self.assertEqual(len(hits), 1)
        hits = json.loads(self.run_script("session-search.py", "--db", db, "--json", "zzzuniqueword"))
        self.assertEqual(len(hits), 1)

        # 纯字母数字词 0 命中：只查一次 FTS（use_like=False），不做 LIKE 全表回扫
        import importlib.util
        spec = importlib.util.spec_from_file_location("session_search", HERE / "session-search.py")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        calls = []
        original = module.hit_rows

        def spy(conn, words, **kwargs):
            calls.append(kwargs.get("use_like"))
            return original(conn, words, **kwargs)

        module.hit_rows = spy
        import contextlib, io
        old_argv = sys.argv
        try:
            sys.argv = ["session-search.py", "--db", str(db), "qqqqmissingtoken"]
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(module.main(), 0)
        finally:
            sys.argv = old_argv
        self.assertEqual(calls, [False])

    def test_handoff_archive_max_bytes_prefers_finished_and_old(self):
        active = "活跃" * 800
        finished = "已终止" * 500
        self.handoff.write_text(
            "# Handoff\n## 当前主线\n"
            f"- **活跃项目（12-26，进行中）**：{active}\n"
            f"- **旧项目（12-20，已终止）**：{finished}\n"
            "## 最近决定\n- 2999-01-01：future note\n", encoding="utf-8")
        total = len(self.handoff.read_bytes())
        self.run_script("handoff-archive.py", "--workspace", self.workspace,
                        "--max-bytes", total - 1000)
        kept = self.handoff.read_text(encoding="utf-8")
        self.assertIn("活跃项目", kept)
        self.assertNotIn("旧项目", kept)
        archive = (self.assistant / "HANDOFF-archive.md").read_text(encoding="utf-8")
        self.assertIn("旧项目", archive)

    def test_handoff_archive_max_bytes_prefers_older_dated_mainline(self):
        old_body = "旧主线" * 200
        new_body = "新主线" * 400
        self.handoff.write_text(
            "# Handoff\n## 当前主线\n"
            f"- **新项目（12-29，进行中）**：{new_body}\n"
            f"- **旧项目（12-20，进行中）**：{old_body}\n", encoding="utf-8")
        total = len(self.handoff.read_bytes())
        # 目标只够搬走一条：先搬日期更旧的那条，即使新条目更大
        self.run_script("handoff-archive.py", "--workspace", self.workspace,
                        "--max-bytes", total - len(old_body.encode()) - 20)
        kept = self.handoff.read_text(encoding="utf-8")
        self.assertIn("新项目", kept)
        self.assertNotIn("旧项目", kept)
        archive = (self.assistant / "HANDOFF-archive.md").read_text(encoding="utf-8")
        self.assertIn("旧项目", archive)

    def test_handoff_archive_emergency_blocks_and_rollback(self):
        # SECTIONS 缩进子行整块移动
        self.handoff.write_text(
            "# Handoff\n## 最近决定\n- 2000-01-01：old decision\n  - child detail\n- keep undated\n",
            encoding="utf-8")
        self.run_script("handoff-archive.py", "--workspace", self.workspace, "--days", 7)
        kept = self.handoff.read_text(encoding="utf-8")
        self.assertNotIn("old decision", kept)
        self.assertNotIn("child detail", kept)
        self.assertIn("keep undated", kept)

        # --max-bytes 把无日期超长主线条目搬走并降到阈值以下
        long_body = "超长主线细节内容" * 1200
        self.handoff.write_text(
            "# Handoff\n## 当前主线\n"
            f"- **大条目**：{long_body}\n  - 子行细节也要一起搬走\n",
            encoding="utf-8")
        self.run_script("handoff-archive.py", "--workspace", self.workspace, "--max-bytes", 5000)
        after = (self.assistant / "HANDOFF.md").read_bytes()
        self.assertLessEqual(len(after), 5000, len(after))
        self.assertNotIn(long_body[:40].encode(), after)
        archive = (self.assistant / "HANDOFF-archive.md").read_text(encoding="utf-8")
        self.assertIn("子行细节也要一起搬走", archive)

        # symlink 交接条拒绝写入
        link_ws = self.workspace / "linkws"
        (link_ws / "assistant").mkdir(parents=True)
        target = link_ws / "real.md"
        target.write_text("# target\n## 最近决定\n- 2000-01-01：old\n", encoding="utf-8")
        (link_ws / "assistant" / "HANDOFF.md").symlink_to(target)
        self.run_script("handoff-archive.py", "--workspace", link_ws, "--days", 7, status=1)
        self.assertIn("old", target.read_text(encoding="utf-8"))

        # Conflict 时回滚归档文件（恢复成原归档字节）
        code = (
            "import importlib.util, sys\n"
            "from pathlib import Path\n"
            "hooks = Path(sys.argv[1])\n"
            "sys.path.insert(0, str(hooks))\n"
            "spec = importlib.util.spec_from_file_location('arch_mod', hooks / 'handoff-archive.py')\n"
            "arch = importlib.util.module_from_spec(spec)\n"
            "spec.loader.exec_module(arch)\n"
            "def fake_store(*a, **k):\n"
            "    raise arch.handoff_store.Conflict('conflict')\n"
            "arch.handoff_store.store = fake_store\n"
            "sys.argv = ['handoff-archive.py', '--workspace', sys.argv[2], '--days', '7']\n"
            "raise SystemExit(arch.main())\n"
        )
        self.handoff.write_text("# Handoff\n## 最近决定\n- 2000-01-01：fresh fact\n", encoding="utf-8")
        archive_path = self.assistant / "HANDOFF-archive.md"
        archive_before = archive_path.read_bytes()
        proc = subprocess.run([sys.executable, "-I", "-c", code, str(HERE), str(self.workspace)],
                              cwd=self.workspace, env=self.env, capture_output=True, text=True, timeout=20)
        self.assertEqual(proc.returncode, 3, proc.stderr + proc.stdout)
        self.assertEqual(archive_path.read_bytes(), archive_before)
        self.assertIn("fresh fact", self.handoff.read_text(encoding="utf-8"))

    def test_maintenance_warns_large_mainline_and_rescues_early(self):
        mem = self.workspace / "memory"
        self.memory_entry(mem, "note.md")
        (mem / "MEMORY.md").write_text("- [note](note.md) — Release schedule\n", encoding="utf-8")
        self.handoff.write_text(
            "# Handoff\n## 当前主线\n- **大项目（12-26，进行中）**：" + "细节" * 900 + "\n",
            encoding="utf-8")
        report = self.run_script("save-mode-maintenance.py", "--workspace", self.workspace, "--dry-run")
        self.assertIn("主线条目过大", report)
        self.assertIn("大项目", report)
        # 超过 10,000 B 即触发救援（旧逻辑要等到 11,800 B），且优先搬无日期旧决定而非活跃主线
        self.handoff.write_text(
            "# Handoff\n## 当前主线\n- **大项目（12-26，进行中）**：" + "细节" * 900 + "\n"
            "## 最近决定\n- 无日期旧决定：" + "旧" * 1800 + "\n", encoding="utf-8")
        before = len(self.handoff.read_bytes())
        self.assertGreater(before, 10_000)
        self.assertLess(before, 11_800)
        report = self.run_script("save-mode-maintenance.py", "--workspace", self.workspace, "--archive")
        self.assertIn("结果：OK", report)
        kept = self.handoff.read_text(encoding="utf-8")
        self.assertIn("大项目", kept)
        self.assertNotIn("无日期旧决定", kept)
        self.assertLessEqual(len(self.handoff.read_bytes()), 9_000)
        archive = (self.assistant / "HANDOFF-archive.md").read_text(encoding="utf-8")
        self.assertIn("无日期旧决定", archive)

    def test_maintenance_dry_run_and_auto_archive_headroom(self):
        mem = self.workspace / "memory"
        self.memory_entry(mem, "note.md")
        (mem / "MEMORY.md").write_text("- [note](note.md) — Release schedule\n", encoding="utf-8")
        store = self.state / "handoff-store" / "HANDOFF.md"
        store.mkdir(parents=True)
        for i in range(3):
            p = store / f"{i:064x}-{i:024x}.md"
            p.write_text(f"v{i}\n", encoding="utf-8")
        self.handoff.write_text("# Handoff\n## 当前主线\n" + ("- **无日期长主线**：" + "细节" * 2500 + "\n") * 2,
                               encoding="utf-8")
        # 此交接条超过 12,000 字节：不带 --dry-run 跑 --archive 应自动强搬腾出空间
        proc = subprocess.run(argv("save-mode-maintenance.py", "--workspace", self.workspace, "--archive"),
                              cwd=self.workspace, env=self.env, capture_output=True, text=True, timeout=30)
        self.assertEqual(proc.returncode, 0, proc.stderr + proc.stdout)
        self.assertIn("结果：OK", proc.stdout)
        raw = self.handoff.read_bytes()
        self.assertLessEqual(len(raw), 12_000)
        self.assertLessEqual(len(raw.decode().splitlines()), 120)

        # --dry-run 不删除任何版本文件，也不生成 sessions.db
        before = sorted(p.name for p in store.glob("*.md"))
        proc = subprocess.run(argv("save-mode-maintenance.py", "--workspace", self.workspace,
                                  "--dry-run", "--session-index"),
                              cwd=self.workspace, env=self.env, capture_output=True, text=True, timeout=30)
        self.assertEqual(proc.returncode, 0, proc.stderr + proc.stdout)
        self.assertEqual(sorted(p.name for p in store.glob("*.md")), before)
        self.assertFalse((self.state / "sessions.db").exists())

    def test_memory_index_refresh_drift_and_trim_defaults(self):
        mem = self.workspace / "memory"
        mem.mkdir()
        (mem / "MEMORY.md").write_text("# 热记忆\n", encoding="utf-8")
        (mem / "foo.md").write_text("---\nname: english-slug\ndescription: 新描述\n---\n\n正文\n",
                                   encoding="utf-8")
        cold = mem / "MEMORY-INDEX.md"
        cold.write_text("- [中文标题](foo.md) — 旧描述\n", encoding="utf-8")

        # 默认不打扰人工精简摘要（无 drift 建议）；显式开启 --advice-index-drift 1 后才报告
        report = json.loads(self.run_script("memory-lint.py", "--memory-dir", mem, "--json", "--strict"))
        self.assertFalse(any("索引描述与 frontmatter 不一致" in a for a in report["advice"]))
        report = json.loads(self.run_script(
            "memory-lint.py", "--memory-dir", mem, "--json", "--strict", "--advice-index-drift", "1"))
        self.assertTrue(any("索引描述与 frontmatter 不一致" in a for a in report["advice"]))
        # --only 只刷新指定文件；保留索引中文标题；refresh 后 drift 消失
        self.run_script("memory-index-sync.py", "--memory-dir", mem, "--refresh", "--only", "foo.md")
        txt = cold.read_text(encoding="utf-8")
        self.assertIn("- [中文标题](foo.md) — 新描述", txt)
        self.assertNotIn("english-slug", txt)
        report = json.loads(self.run_script(
            "memory-lint.py", "--memory-dir", mem, "--json", "--strict", "--advice-index-drift", "1"))
        self.assertFalse(any("索引描述与 frontmatter 不一致" in a for a in report["advice"]))

        # trim 默认目录跟随 --workspace 的 <workspace>/memory/，首段超长时不取短尾段
        cold.write_text("- [长条](foo.md) — 核心主描述内容很长需要截断保留住，后半句补充；短尾段不该留\n",
                        encoding="utf-8")
        self.run_script("memory-index-trim.py", "--workspace", self.workspace, "--max-chars", 32)
        line = cold.read_text(encoding="utf-8").strip()
        self.assertIn("核心主描述", line)
        self.assertNotIn("短尾段", line)

    def test_memory_index_trim_dry_run_and_first_segment(self):
        mem = self.workspace / "memory"
        mem.mkdir()
        index = mem / "MEMORY.md"
        original = (
            "- [Short](short.md) — keep me\n"
            "- [Long](long.md) — first part；second part that should disappear\n"
            "- [NoDesc](no.md)\n")
        index.write_text(original, encoding="utf-8")
        flags = ["--index", index, "--max-chars", 50]
        self.run_script("memory-index-trim.py", *flags, "--dry-run")
        self.assertEqual(index.read_text(encoding="utf-8"), original)
        self.run_script("memory-index-trim.py", *flags)
        self.assertEqual(index.read_text(encoding="utf-8").splitlines(), [
            "- [Short](short.md) — keep me",
            "- [Long](long.md) — first part",
            "- [NoDesc](no.md)",
        ])

    def test_maintenance_is_workspace_scoped_and_backup_optional(self):
        mem = self.workspace / "memory"
        self.memory_entry(mem, "note.md")
        (mem / "MEMORY.md").write_text("- [note](note.md) — note\n", encoding="utf-8")
        report = self.run_script("save-mode-maintenance.py", "--workspace", self.workspace,
                                 "--backup", "--backup-dir", self.workspace / "backups")
        self.assertIn("交接条：", report)
        self.assertIn("未找到备份工具", report)
        self.assertIn("结果：OK", report)
        self.assertFalse((self.state / "handoff-store" / "HANDOFF.md").exists())

    def test_maintenance_backup_r2_upload_is_explicit(self):
        mem = self.workspace / "memory"
        self.memory_entry(mem, "note.md")
        (mem / "MEMORY.md").write_text("- [note](note.md) — note\n", encoding="utf-8")
        record = self.workspace / "backup-argv.json"
        fake = self.workspace / "fake-backup.py"
        fake.write_text(
            "import json, pathlib, sys\n"
            "args = sys.argv[1:]\n"
            "pathlib.Path(r'" + str(record) + "').write_text(json.dumps(args))\n"
            "out = pathlib.Path(args[args.index('--out') + 1])\n"
            "out.mkdir(parents=True, exist_ok=True)\n"
            "(out / 'save-mode-backup-test.tar.gz').write_bytes(b'x')\n",
            encoding="utf-8")
        out = self.workspace / "backups"
        cases = (([], None), (["--no-r2-upload"], False),
                 (["--r2-upload"], True), (["--upload-r2"], True))
        for extra, expect in cases:
            report = self.run_script("save-mode-maintenance.py", "--workspace", self.workspace,
                                     "--backup", "--backup-tool", fake, "--backup-dir", out, *extra)
            self.assertIn("结果：OK", report)
            recorded = json.loads(record.read_text(encoding="utf-8"))
            self.assertIn("--workspace", recorded)
            self.assertIn("--out", recorded)
            if expect is None:
                self.assertNotIn("--r2-upload", recorded, extra)
                self.assertNotIn("--no-r2-upload", recorded, extra)
            elif expect:
                self.assertIn("--r2-upload", recorded, extra)
                self.assertNotIn("--no-r2-upload", recorded, extra)
            else:
                self.assertIn("--no-r2-upload", recorded, extra)
                self.assertNotIn("--r2-upload", recorded, extra)
        report = self.run_script("save-mode-maintenance.py", "--workspace", self.workspace,
                                 "--backup", "--backup-tool", fake, "--backup-dir", out,
                                 "--backup-keep", "3")
        self.assertIn("结果：OK", report)
        recorded = json.loads(record.read_text(encoding="utf-8"))
        self.assertIn("--keep", recorded)
        self.assertEqual(recorded[recorded.index("--keep") + 1], "3")

    def test_maintenance_warns_when_archive_dir_grows(self):
        mem = self.workspace / "memory"
        self.memory_entry(mem, "note.md")
        (mem / "MEMORY.md").write_text("- [note](note.md) — note\n", encoding="utf-8")
        archive_dir = self.state / "session-archive"
        archive_dir.mkdir(parents=True)
        for i in range(201):
            (archive_dir / f"20260101-000000-old-{i:03d}.jsonl.gz").write_bytes(b"x")
        report = self.run_script("save-mode-maintenance.py", "--workspace", self.workspace, "--dry-run")
        self.assertIn("会话归档：201 个文件", report)
        self.assertIn("超过提醒阈值", report)

    def test_maintenance_snapshots_live_jsonl(self):
        import gzip
        import re
        mem = self.workspace / "memory"
        self.memory_entry(mem, "note.md")
        (mem / "MEMORY.md").write_text("- [note](note.md) — note\n", encoding="utf-8")
        slug = re.sub(r"[^a-zA-Z0-9-]", "-", str(self.workspace))
        tdir = self.workspace / "test-config" / "projects" / slug
        tdir.mkdir(parents=True)
        source = tdir / "s1.jsonl"
        source.write_text('{"a":1}\n', encoding="utf-8")
        snap_dir = self.state / "session-snapshots"
        report = self.run_script("save-mode-maintenance.py", "--workspace", self.workspace)
        self.assertIn("会话快照：更新 1 个 jsonl", report)
        snap = snap_dir / "s1.jsonl.gz"
        self.assertTrue(snap.is_file())
        self.assertEqual(snap.stat().st_mode & 0o777, 0o600)
        self.assertEqual(snap_dir.stat().st_mode & 0o777, 0o700)
        self.assertEqual(gzip.decompress(snap.read_bytes()), source.read_bytes())
        state = json.loads((snap_dir / "snapshots.json").read_text(encoding="utf-8"))
        self.assertEqual(state["s1.jsonl"]["size"], source.stat().st_size)
        mtime = snap.stat().st_mtime
        report = self.run_script("save-mode-maintenance.py", "--workspace", self.workspace)
        self.assertIn("更新 0 个 jsonl，未变 1 个", report)
        self.assertEqual(snap.stat().st_mtime, mtime)
        with source.open("a", encoding="utf-8") as fh:
            fh.write('{"b":2}\n')
        report = self.run_script("save-mode-maintenance.py", "--workspace", self.workspace)
        self.assertIn("会话快照：更新 1 个 jsonl", report)
        self.assertEqual(gzip.decompress(snap.read_bytes()), source.read_bytes())
        source.unlink()
        self.run_script("save-mode-maintenance.py", "--workspace", self.workspace)
        self.assertTrue(snap.is_file())
        source.write_text('{"c":3}\n', encoding="utf-8")
        report = self.run_script("save-mode-maintenance.py", "--workspace", self.workspace, "--dry-run")
        self.assertIn("[dry-run] 会话快照：将更新 1 个 jsonl", report)
        self.assertNotEqual(gzip.decompress(snap.read_bytes()), source.read_bytes())
        report = self.run_script("save-mode-maintenance.py", "--workspace", self.workspace,
                                 "--skip-session-snapshots")
        self.assertIn("会话快照：已跳过", report)
        for i in range(101):
            (snap_dir / f"old-{i:03d}.jsonl.gz").write_bytes(b"x")
        report = self.run_script("save-mode-maintenance.py", "--workspace", self.workspace, "--dry-run")
        self.assertIn("会话快照 102 个", report)
        self.assertIn("超过提醒阈值", report)

    def test_capture_redacts_and_dedupes_by_original_timestamp(self):
        first = self.reply('password="two words" <system-reminder>not a prompt</system-reminder>',
                           "Authorization: Bearer example-token", 90)
        later = self.reply("next prompt", "next reply", 2)
        write_rows(self.transcript, first)
        original = self.transcript.read_bytes()
        self.run_script("session-end-capture.py", event=self.event)
        self.assertEqual(self.transcript.read_bytes(), original)
        saved = read_rows(self.inbox)[0]
        self.assertEqual(set(saved), {"ts", "session_id", "last_user", "last_assistant"})
        self.assertNotIn("two words", saved["last_user"])
        self.assertNotIn("not a prompt", saved["last_user"])
        self.assertNotIn("example-token", saved["last_assistant"])
        self.assertEqual(self.inbox.stat().st_mode & 0o777, 0o600)
        for log in (later, later + [message("user", "unfinished", uuid="new")], first):
            write_rows(self.transcript, log)
            self.run_script("session-end-capture.py", event=self.event)
        saved = read_rows(self.inbox)
        self.assertEqual(len(saved), 1)
        self.assertEqual(saved[0]["last_assistant"], "next reply")
        self.assertEqual(saved[0]["ts"], later[-1]["timestamp"])
        self.assertTrue(self.run_script("session-start-context.py"))
        self.run_script("session-ack.py")
        self.assertFalse(self.run_script("session-start-context.py"))

    def test_capture_falls_back_to_last_prompt_row(self):
        when = (self.now - timedelta(seconds=10)).isoformat()
        write_rows(self.transcript, [
            result("old", "..."),
            call("Bash", "old"),
            result("old", "..."),
            {"type": "last-prompt", "lastPrompt": "last-prompt 问题"},
            message("assistant", [{"type": "text", "text": "last-prompt 回复"}], timestamp=when),
        ])
        self.run_script("session-end-capture.py", event=self.event)
        saved = read_rows(self.inbox)[0]
        self.assertEqual(saved["last_user"], "last-prompt 问题")
        self.assertEqual(saved["last_assistant"], "last-prompt 回复")

    def test_start_context_ignores_current_session(self):
        self.state.mkdir(parents=True, exist_ok=True)
        write_rows(self.inbox, [
            {"ts": "2026-12-04T00:00:00+00:00", "session_id": "current"},
            {"ts": "2026-12-04T00:00:01+00:00", "session_id": "other-1"},
            {"ts": "2026-12-04T00:00:02+00:00", "session_id": "other-2"},
        ])
        (self.state / "last-seen").write_text("2000-01-01T00:00:00+00:00\n", encoding="utf-8")
        self.assertIn("有 2 条", self.run_script("session-start-context.py", event={"session_id": "current"}))
        self.assertIn("天前", self.run_script("session-start-context.py", event={"session_id": "current"}))
        self.assertIn("有 3 条", self.run_script("session-start-context.py", event={"session_id": "unknown"}))

    def test_preview_retention_opt_out_and_no_overflow_archive(self):
        flags = ["--retention-days", 1, "--max-records", 1, "--preview-chars", 12]
        write_rows(self.transcript, self.reply("old", "never revived", 2 * 86400))
        self.run_script("session-end-capture.py", *flags, event=self.event)
        self.assertFalse(self.inbox.exists())
        for seconds_ago in (10, 2):
            write_rows(self.transcript, self.reply("question", "a" * 20, seconds_ago))
            self.run_script("session-end-capture.py", *flags, event={**self.event, "session_id": str(seconds_ago)})
        kept = read_rows(self.inbox)
        self.assertEqual([row["session_id"] for row in kept], ["2"])
        self.assertEqual(len(kept[0]["last_assistant"]), 12)
        self.assertFalse(self.inbox.with_suffix(".jsonl.1").exists())
        self.run_script("session-end-capture.py", *flags, "--disabled", event=self.event)
        self.assertEqual(read_rows(self.inbox), kept)
        kept[0]["ts"] = (self.now - timedelta(days=2)).isoformat()
        write_rows(self.inbox, kept)
        self.run_script("session-end-capture.py", *flags, "--prune")
        self.assertEqual(read_rows(self.inbox), [])

    def test_example_commands_install_with_paths_containing_spaces(self):
        installed = self.workspace / "hooks"
        shutil.copytree(HERE, installed, ignore=shutil.ignore_patterns("__pycache__"))
        config = json.loads((installed / "settings.example.json").read_text(encoding="utf-8"))["hooks"]
        self.assertEqual(set(config), {"SessionStart", "Stop", "PreToolUse"})
        cases = {"SessionStart": ("[Save Mode]", {"source": "startup"}),
                 "Stop": ("systemMessage", {}),
                 "PreToolUse": ("permissionDecision", {"tool_name": "MultiEdit",
                                   "tool_input": {"file_path": str(self.handoff)}})}
        write_rows(self.transcript, [message("user", "继续", uuid="fixture-turn")])
        for event, (expected, extra) in cases.items():
            hook = config[event][0]["hooks"][0]
            self.assertEqual(hook["type"], "command")
            proc = subprocess.run(["sh", "-c", hook["command"]], cwd=self.assistant, env=self.env,
                                  input=json.dumps({**self.event, **extra}), text=True,
                                  encoding="utf-8", capture_output=True, timeout=20)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertIn(expected, proc.stdout)
        self.assertFalse(self.inbox.exists())


if __name__ == "__main__":
    unittest.main(verbosity=2)
