from __future__ import annotations

import base64
import os
import re
from functools import lru_cache

_SECRET_NAME = re.compile(
    r"(api[_-]?key|access[_-]?key|secret|token|passw|credential|authorization|bearer)",
    re.IGNORECASE,
)

_ENV_SKIP = {
    "PATH",
    "HOME",
    "PWD",
    "SHELL",
    "TERM",
    "USER",
    "LOGNAME",
    "TMPDIR",
    "LANG",
    "LC_ALL",
    "OPENCODE",
    "OPENCODE_SESSION_ID",
    "OPENCODE_TERMINAL",
    "AI_AGENT",
}


@lru_cache(maxsize=1)
def _env_secrets() -> tuple[str, ...]:
    """Environment values that belong to secret-looking variables, longest first."""
    found: set[str] = set()
    for key, value in os.environ.items():
        if not value or len(value) < 8 or key.upper() in _ENV_SKIP:
            continue
        if key.upper().startswith("TG_") or _SECRET_NAME.search(key):
            found.add(value)
            try:
                encoded = base64.b64encode(value.encode()).decode()
                if encoded != value:
                    found.add(encoded)
            except Exception:  # noqa: BLE001
                pass
    return tuple(sorted(found, key=len, reverse=True))


_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (
        re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?-----END [A-Z ]*PRIVATE KEY-----", re.DOTALL),
        "[REDACTED_PRIVATE_KEY]",
    ),
    (re.compile(r"(Authorization:\s*Basic\s+)[A-Za-z0-9+/=]+", re.IGNORECASE), r"\1[REDACTED]"),
    (re.compile(r"(Bearer\s+)[A-Za-z0-9\-._~+/=]+", re.IGNORECASE), r"\1[REDACTED]"),
    (re.compile(r"\beyJ[A-Za-z0-9\-_=]+\.eyJ[A-Za-z0-9\-_=]+\.[A-Za-z0-9\-_=]+\b"), "[REDACTED_JWT]"),
    (re.compile(r"\bAKIA[0-9A-Z]{16}\b"), "[REDACTED_AWS_KEY]"),
    (re.compile(r"\b(?:sk|sk_live|sk_test|rk)_[A-Za-z0-9]{16,}\b"), "[REDACTED_KEY]"),
    (re.compile(r"\bsk-[A-Za-z0-9]{20,}\b"), "[REDACTED_KEY]"),
    (re.compile(r"\bgh[pousr]_[A-Za-z0-9]{20,}\b"), "[REDACTED_GITHUB_TOKEN]"),
    (re.compile(r"\bgithub_pat_[A-Za-z0-9_]{20,}\b"), "[REDACTED_GITHUB_TOKEN]"),
    (re.compile(r"\bxox[baprs]-[A-Za-z0-9-]{10,}\b"), "[REDACTED_SLACK_TOKEN]"),
    (re.compile(r"\bAIza[0-9A-Za-z\-_]{30,}\b"), "[REDACTED_GOOGLE_KEY]"),
    # dotenv-style lines: keep the key name, drop the value
    (re.compile(r"^([A-Za-z_][A-Z0-9_]*)\s*=\s*\S.*$", re.MULTILINE), r"\1=[REDACTED]"),
    # generic key/token/secret assignments in prose or JSON
    (
        re.compile(
            r"(\b(?:api[_-]?key|api[_-]?token|access[_-]?token|auth[_-]?token|secret[_-]?key|"
            r"secret[_-]?token|password|passwd|client[_-]?secret)\b[\"'\s:=]+)([A-Za-z0-9\-._~+/]{8,})",
            re.IGNORECASE,
        ),
        r"\1[REDACTED]",
    ),
)


def redact(text: str) -> str:
    """Remove credentials from text before it leaves the process."""
    if not text:
        return text
    out = text
    for secret in _env_secrets():
        if secret in out:
            out = out.replace(secret, "[REDACTED]")
    for pattern, replacement in _PATTERNS:
        out = pattern.sub(replacement, out)
    return out


def redact_short(text: str, limit: int) -> str:
    return redact(text)[:limit]
