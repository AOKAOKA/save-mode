"""Helpers for the documented flat Markdown memory index format."""

import os
import re
from pathlib import Path

INDEX_NAME = "MEMORY.md"
COLD_INDEX_NAME = "MEMORY-INDEX.md"
INDEX_NAMES = (INDEX_NAME, COLD_INDEX_NAME)
ENTRY = re.compile(r"^\s*[-+*]\s+\[([^\]\n]+)\]\(([^)\n]+)\)(.*)$")
LOCAL_FILE = re.compile(r"[^/\\:#()<>\x00-\x1f]+\.md")


def default_memory_dir(workspace):
    local = workspace / "memory"
    if (local / INDEX_NAME).is_file():
        return local
    slug = re.sub(r"[^a-zA-Z0-9-]", "-", str(workspace))
    config = Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude").expanduser()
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


def frontmatter(text):
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        return {}
    result = {}
    for line in lines[1:]:
        if line.strip() == "---":
            return result
        if not line or line[0].isspace() or ":" not in line:
            continue
        key, value = line.split(":", 1)
        result[key.strip()] = value.strip().strip('"\'').strip()
    return {}  # Missing closing delimiter.