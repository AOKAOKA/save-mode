"""Ensure UTF-8 stdio even under `python -I` on non-UTF-8 Windows consoles."""

import sys


def ensure_utf8_stdio():
    """`python -I` ignores PYTHONIOENCODING, so configure the streams directly."""
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except (ValueError, OSError):
                pass
