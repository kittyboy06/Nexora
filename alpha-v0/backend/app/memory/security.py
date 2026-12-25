"""Security gate, deterministic secret scrubbing, and integrity hashing for Memory."""

import hashlib
import re
from typing import Optional, Tuple

from backend.app.memory.models import SensitivityLevel

SECRET_PATTERNS = [
    re.compile(r"\bgh[pousr]_[A-Za-z0-9_]{30,}\b"),
    re.compile(r"\bsk-[A-Za-z0-9_\-]{20,}\b"),
    re.compile(r"\bAIza[0-9A-Za-z\-_]{35}\b"),
    re.compile(r"(?i)\bbearer\s+[A-Za-z0-9\-_.~+/]{20,}"),
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"),
    re.compile(r"(?i)\b(password|secret|api_key|token|access_key)\s*[:=]\s*['\"][^\s'\"]{6,}['\"]"),
]


class MemorySecurityException(ValueError):
    """Raised when proposed memory violates security rules."""


class MemorySecurityGate:
    """Enforces zero-secret storage and deterministic integrity hashing."""

    @staticmethod
    def scrub_secrets(text: str) -> str:
        """Replace all recognized credential, token, and secret patterns with [REDACTED_SECRET]."""
        scrubbed = text
        for pattern in SECRET_PATTERNS:
            scrubbed = pattern.sub("[REDACTED_SECRET]", scrubbed)
        return scrubbed

    @staticmethod
    def contains_secret(text: str) -> Tuple[bool, Optional[str]]:
        """Check if text contains any recognized secret, token, or password pattern."""
        for pattern in SECRET_PATTERNS:
            match = pattern.search(text)
            if match:
                matched_snippet = match.group(0)
                redacted_snippet = (
                    matched_snippet[:4] + "..." + matched_snippet[-3:]
                    if len(matched_snippet) > 8
                    else "***"
                )
                return True, f"Detected potential credential pattern ({redacted_snippet})"
        return False, None

    @staticmethod
    def compute_version_hash(key: str, value: str, sensitivity: SensitivityLevel | str) -> str:
        """Compute deterministic SHA-256 integrity hash for a memory record."""
        sens_str = sensitivity.value if isinstance(sensitivity, SensitivityLevel) else str(sensitivity)
        payload = f"{key.strip()}:::{value.strip()}:::{sens_str}".encode("utf-8")
        return hashlib.sha256(payload).hexdigest()

    @staticmethod
    def verify_integrity(key: str, value: str, sensitivity: SensitivityLevel | str, version_hash: str) -> bool:
        """Verify record content matches the recorded cryptographic version hash."""
        return MemorySecurityGate.compute_version_hash(key, value, sensitivity) == version_hash
