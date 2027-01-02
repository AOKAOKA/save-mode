"""Ensure UTF-8 stdio even under `python -I` on non-UTF-8 Windows consoles."""

import sys


def ensure_utf8_stdio():
    """`python -I` ignores PYTHONIOENCODING, so configure the streams directly."""
    for stream in (sys.stdin, sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            try:
                # Hook payloads must be decoded strictly as UTF-8. A malformed payload
                # should fail safely instead of acting on a mojibake path.
                stream.reconfigure(encoding="utf-8", errors="strict" if stream is sys.stdin else "replace")
            except (ValueError, OSError):
                pass
