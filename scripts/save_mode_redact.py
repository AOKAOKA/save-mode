"""Shared redaction for text that leaves the workspace (previews, search index)."""

import re

REDACTIONS = (
    (re.compile(r"-----BEGIN [^\n-]*PRIVATE KEY(?: BLOCK)?-----.*?"
                r"(?:-----END [^\n-]*PRIVATE KEY(?: BLOCK)?-----|\Z)", re.DOTALL),
     "[REDACTED]"),
    (re.compile(r"(?i)\b((?:bearer|basic|token|digest)\s+)[A-Za-z0-9._~+/=-]+"), r"\1[REDACTED]"),
    (re.compile(r"(?i)((?:\b[\w-]*(?:api[_-]?key|token|secret|password|passwd|passphrase)[\w-]*\b"
                r"|\b(?:authorization|x-api-key)\b"
                r"|密钥|口令|密码|令牌)[\"']?\s*[:=：]\s*)"
                r"(?:\"(?:\\.|[^\"\\])*\"|'(?:\\.|[^'\\])*'|[^\s,;]+)"), r"\1[REDACTED]"),
    (re.compile(r"\b(?:sk-|sk_(?:live|test)_|rk_(?:live|test)_|gh[pousr]_|github_pat_"
                r"|wbk[-_]|as_sk[-_]|AKIA|ASIA|AIza|xox[baprs]-)[A-Za-z0-9_-]{8,}\b"),
     "[REDACTED]"),
    (re.compile(r"\beyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{8,}"),
     "[REDACTED]"),
    (re.compile(r"(https?://)[^\s/@:]+:[^\s/@]+@"), r"\1[REDACTED]@"),
)


def redact(text):
    for pattern, replacement in REDACTIONS:
        text = pattern.sub(replacement, text)
    return text
