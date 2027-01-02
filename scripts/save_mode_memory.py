"""Helpers for the documented flat Markdown memory index format."""

import json
import os
import re
from pathlib import Path

INDEX_NAME = "MEMORY.md"
COLD_INDEX_NAME = "MEMORY-INDEX.md"
INDEX_NAMES = (INDEX_NAME, COLD_INDEX_NAME)
ENTRY = re.compile(r"^\s*[-+*]\s+\[([^\]\n]+)\]\(([^)\n]+)\)(.*)$")
LOCAL_FILE = re.compile(r"[^/\\:#()<>\x00-\x1f]+\.md")


def default_memory_dir(workspace, config_dir=None):
    for local in (workspace / "memory", workspace / "assistant" / "memory"):
        if local.is_dir():
            return local
    slug = re.sub(r"[^a-zA-Z0-9-]", "-", str(workspace))
    config = Path(config_dir or os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude").expanduser()
    return config / "projects" / slug / "memory"


def index_files(directory):
    """Existing hot/cold index files, hot first."""
    return [directory / name for name in INDEX_NAMES if (directory / name).is_file()]


def index_entries(text):
    for line in text.splitlines():
        match = ENTRY.fullmatch(line)
        if not match:
            continue
        title, target, description = match.groups()
        name = target.split("#", 1)[0].strip().removeprefix("./")
        if LOCAL_FILE.fullmatch(name) and not name.startswith(".") and name not in INDEX_NAMES:
            yield title, name, description.strip().lstrip("—–-:").strip()


def scalar(value: str) -> str:
    """Decode the JSON-quoted scalars written by memory-write, stripping YAML quotes."""
    text = value.strip()
    if len(text) >= 2 and text[0] == text[-1] and text[0] in {"'", '"'}:
        if text[0] == '"':
            try:
                decoded = json.loads(text)
                return decoded if isinstance(decoded, str) else text[1:-1]
            except ValueError:
                return text[1:-1]
        return text[1:-1].replace("''", "'")
    return text


def frontmatter(text):
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        return {}
    result = {}
    section = None
    for line in lines[1:]:
        if line.strip() == "---":
            return result
        if not line or line[0].isspace() and ":" not in line:
            continue
        if line[0].isspace():
            if section and ":" in line:
                key, value = line.strip().split(":", 1)
                result[f"{section}.{key.strip()}"] = scalar(value)
            continue
        if ":" not in line:
            continue
        key, value = line.split(":", 1)
        key = key.strip()
        result[key] = scalar(value)
        section = key if not value.strip() else None
    return {}  # Missing closing delimiter.