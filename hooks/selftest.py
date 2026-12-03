#!/usr/bin/env python3
"""可靠性钩子自检：不依赖模型，逐项跑脚本并断言输出。

覆盖 protocol-check、memory-lint、handoff-guard。
用法：python3 -I hooks/selftest.py
"""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
PY = sys.executable or "python3"
results: list[tuple[str, bool, str]] = []


def check(name: str, fn) -> None:
    try:
        fn()
        results.append((name, True, ""))
        print("[PASS] " + name)
    except Exception as exc:
        results.append((name, False, str(exc)))
        print("[FAIL] %s：%s" % (name, exc))


def run(script: str, args: list[str], stdin_text: str = "{}"):
    cmd = [PY, "-I", str(HERE / script)] + args
    proc = subprocess.run(
        cmd, input=stdin_text.encode("utf-8"),
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=30,
    )
    return (
        proc.returncode,
        proc.stdout.decode("utf-8", "replace"),
        proc.stderr.decode("utf-8", "replace"),
    )


def test_protocol_check() -> None:
    with tempfile.TemporaryDirectory() as td:
        td_path = Path(td)
        handoff = td_path / "HANDOFF.md"
        handoff.write_text("# 交接条\n", encoding="utf-8")
        state = td_path / "state"
        transcript = td_path / "t.jsonl"

        def write(lines):
            with transcript.open("w", encoding="utf-8") as handle:
                for obj in lines:
                    handle.write(json.dumps(obj, ensure_ascii=False) + "\n")

        event = {"session_id": "s1", "transcript_path": str(transcript), "cwd": td}
        write([
            {"type": "user", "message": {"role": "user", "content": "干活"}},
            {"type": "assistant", "message": {"role": "assistant",
                                               "content": [{"type": "text", "text": "完成"}]}},
        ])
        rc, out, err = run("protocol-check.py", [
            "--handoff", str(handoff), "--state-dir", str(state),
        ], json.dumps(event))
        assert rc == 0, err
        assert json.loads(out.strip()).get("decision") == "block", out

        rc, out, err = run("protocol-check.py", [
            "--handoff", str(handoff), "--state-dir", str(state),
        ], json.dumps(event))
        assert rc == 0 and out.strip() == "", out

        write([
            {"type": "user", "message": {"role": "user", "content": "干活"}},
            {"type": "assistant", "message": {"role": "assistant", "content": [
                {"type": "tool_use", "name": "Read", "input": {"file_path": str(handoff)}},
            ]}},
        ])
        event2 = {"session_id": "s2", "transcript_path": str(transcript), "cwd": td}
        rc, out, err = run("protocol-check.py", [
            "--handoff", str(handoff), "--state-dir", str(state),
        ], json.dumps(event2))
        assert rc == 0 and out.strip() == "", out
        assert (state / "protocol" / "ok" / "s2").is_file()


def test_memory_lint() -> None:
    with tempfile.TemporaryDirectory() as td:
        mem = Path(td) / "memory"
        mem.mkdir()
        index = mem / "MEMORY.md"
        index.write_text(
            "- [A](a.md) — ok\n"
            "- [A](a.md) — 重复\n"
            "- [M](missing.md) — 缺失\n"
            "- [Long](long.md) — " + "x" * 250 + "\n",
            encoding="utf-8",
        )
        (mem / "a.md").write_text("---\nname: a\ndescription: ok\n---\n", encoding="utf-8")
        (mem / "b.md").write_text("没有 frontmatter\n", encoding="utf-8")

        rc, out, err = run("memory-lint.py", ["--memory-dir", str(mem), "--json"])
        assert rc == 0, err
        result = json.loads(out)
        assert "missing.md" in result["missing"] and "long.md" in result["missing"]
        assert "b.md" in result["unindexed"]
        assert "a.md" in result["duplicates"]
        assert "b.md" in result["missing_frontmatter"]
        assert result["long_lines"]

        (mem / "b.md").unlink()
        index.write_text("- [A](a.md) — ok\n", encoding="utf-8")
        rc, out, err = run("memory-lint.py", ["--memory-dir", str(mem), "--json"])
        assert not json.loads(out)["errors"]


def test_handoff_guard() -> None:
    with tempfile.TemporaryDirectory() as td:
        td_path = Path(td)
        handoff = td_path / "HANDOFF.md"
        state = td_path / "state"
        handoff.write_text("\n".join("第 %d 行" % i for i in range(130)) + "\n", encoding="utf-8")
        event = {"session_id": "s1", "tool_name": "Edit",
                 "tool_input": {"file_path": str(handoff)}}
        rc, out, err = run("handoff-guard.py", [
            "--handoff", str(handoff), "--state-dir", str(state),
        ], json.dumps(event))
        assert rc == 0, err
        assert "systemMessage" in out, out
        history = state / "handoff-history.jsonl"
        assert history.is_file()
        record = json.loads(history.read_text(encoding="utf-8").splitlines()[-1])
        assert record["lines"] == 130
        assert record["session_id"] == "s1"

        handoff.write_text("# 小交接条\n", encoding="utf-8")
        rc, out, err = run("handoff-guard.py", [
            "--handoff", str(handoff), "--state-dir", str(state),
        ], json.dumps(event))
        assert rc == 0 and out.strip() == "", out


def main() -> int:
    check("protocol-check 未读未写拦截一次", test_protocol_check)
    check("memory-lint 缺失/未索引/重复/缺字段/超长", test_memory_lint)
    check("handoff-guard 版本记录与超限提醒", test_handoff_guard)
    passed = sum(1 for _, ok, _ in results if ok)
    print("\n通过 %d/%d" % (passed, len(results)))
    return 0 if passed == len(results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
