from __future__ import annotations

import re
from typing import Iterable

_KEY_PATTERNS = [
    re.compile(r"sk-ant-[A-Za-z0-9_\-]{8,}"),
    re.compile(r"sk-[A-Za-z0-9_\-]{16,}"),
    re.compile(r"AKIA[0-9A-Z]{12,}"),
]
_EMAIL = re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")
_CARD = re.compile(r"\b(?:\d[ -]?){13,19}\b")


def redact_text(text: str, *, secrets: Iterable[str] = (), pii: bool = True) -> str:
    """Redact configured secrets, key-shaped strings, and (optionally) obvious PII."""
    out = text
    for secret in sorted((s for s in secrets if s), key=len, reverse=True):
        out = out.replace(secret, "***")
    for pat in _KEY_PATTERNS:
        out = pat.sub("***", out)
    if pii:
        out = _EMAIL.sub("[email]", out)
        out = _CARD.sub("[number]", out)
    return out
