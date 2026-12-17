"""Global secret scrubbing boundary for transcripts, logs, and work items."""

from __future__ import annotations

import re

from backend.app.memory.security import MemorySecurityGate, SECRET_PATTERNS

_KV_SECRET_PATTERNS = [
    re.compile(
        r"(?i)(api[_-]?key|secret|token|password|auth|bearer)\s*[:=]\s*['\"]?([a-zA-Z0-9_\-\.\:\@\/\+=]{6,})['\"]?"
    ),
    re.compile(r"(?i)bearer\s+([a-zA-Z0-9_\-\.\:\@\/\+=]{10,})"),
]


def scrub_secrets(text: str, *, replacement: str = "[REDACTED_SECRET]", include_kv: bool = False) -> str:
    """Scrub sensitive credentials, tokens, and keys from any text."""
    if not text:
        return "" if not include_kv else text
    scrubbed = text
    if include_kv:
        for pat in _KV_SECRET_PATTERNS:
            def _replacer(m: re.Match) -> str:
                full = m.group(0)
                secret = m.group(1) if len(m.groups()) == 1 else m.group(2)
                return full.replace(secret, replacement)

            scrubbed = pat.sub(_replacer, scrubbed)
    if replacement == "[REDACTED_SECRET]":
        return MemorySecurityGate.scrub_secrets(scrubbed)
    for pattern in SECRET_PATTERNS:
        scrubbed = pattern.sub(replacement, scrubbed)
    return scrubbed
