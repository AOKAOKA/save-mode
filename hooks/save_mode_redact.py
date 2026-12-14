"""Shared redaction for text that leaves the workspace (previews, search index)."""

import re

REDACTIONS = (
    (re.compile(r"-----BEGIN [^\n-]*PRIVATE KEY-----.*?(?:-----END [^\n-]*PRIVATE KEY-----|\Z)", re.DOTALL),
     "[REDACTED]"),
    (re.compile(r"(?i)\b((?:bearer|basic)\s+)[A-Za-z0-9._~+/=-]+"), r"\1[REDACTED]"),
    (re.compile(r"(?i)((?:\b(?:api[_-]?key|[\w-]*token|secret|password|passwd|authorization|x-api-key)\b"
                r"|密钥|口令|密码|令牌)[\"']?\s*[:=：]\s*)"
                r"(?:\"(?:\\.|[^\"\\])*\"|'(?:\\.|[^'\\])*'|[^\s,;]+)"), r"\1[REDACTED]"),
    (re.compile(r"\b(?:sk-|gh[pousr]_|github_pat_|wbk[-_]|as_sk[-_]|AKIA)[A-Za-z0-9_-]{8,}\b"), "[REDACTED]"),
    (re.compile(r"(https?://)[^\s/@:]+:[^\s/@]+@"), r"\1[REDACTED]@"),
)


def redact(text):
    for pattern, replacement in REDACTIONS:
        text = pattern.sub(replacement, text)
    return text
