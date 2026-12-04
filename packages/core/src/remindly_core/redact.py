"""Remove secrets from chat text before it reaches an AI model.

The privacy page promises this, so it's applied to every transcript sent for
extraction. Stored messages keep their original text (they're the proof shown
to users); only what leaves for the model is redacted.

Patterns favour catching real credentials over avoiding every false positive:
replacing a harmless token-looking string costs little.
"""

from __future__ import annotations

import re

REDACTED = "[redacted]"

_PATTERNS: list[re.Pattern[str]] = [
    # Private key blocks
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?-----END [A-Z ]*PRIVATE KEY-----", re.S),
    # Provider tokens with recognisable prefixes
    re.compile(
        r"\b(?:sk|pk|rk)-(?:proj-|ant-|live_|test_)?[A-Za-z0-9_\-]{16,}"
    ),  # OpenAI/Anthropic/Stripe-style
    re.compile(r"\b(?:sk|pk|rk)_(?:live|test)_[A-Za-z0-9]{16,}"),  # Stripe
    re.compile(r"\bgsk_[A-Za-z0-9]{20,}"),  # Groq
    re.compile(r"\bxox[abprs]-[A-Za-z0-9\-]{10,}"),  # Slack
    re.compile(r"\bxapp-[A-Za-z0-9\-]{10,}"),  # Slack app token
    re.compile(r"\bgh[pousr]_[A-Za-z0-9]{30,}"),  # GitHub
    re.compile(r"\bgithub_pat_[A-Za-z0-9_]{30,}"),
    re.compile(r"\bglpat-[A-Za-z0-9_\-]{20,}"),  # GitLab
    re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b"),  # AWS access key id
    re.compile(r"\bAIza[0-9A-Za-z_\-]{35}"),  # Google API key
    re.compile(r"\bnpm_[A-Za-z0-9]{30,}"),
    re.compile(r"\b[MN][A-Za-z\d]{23,25}\.[\w-]{6}\.[\w-]{27,40}"),  # Discord bot token
    re.compile(r"\beyJ[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{10,}"),  # JWT
    # Credentials inside connection strings: scheme://user:password@host
    re.compile(r"(?<=://)[^\s:/@]+:[^\s@/]+(?=@)"),
]

# "password: hunter2", "api_key=abc123", "secret -> xyz": keep the label, drop the value.
_LABELLED = re.compile(
    r"(?i)\b((?:pass(?:word|wd)?|pwd|secret|token|api[_\- ]?key|access[_\- ]?key|"
    r"client[_\- ]?secret|auth)\b\s*(?:is|=|:|->)\s*)(\"[^\"]+\"|'[^']+'|\S+)"
)


def redact(text: str) -> str:
    for pattern in _PATTERNS:
        text = pattern.sub(REDACTED, text)
    return _LABELLED.sub(lambda m: m.group(1) + REDACTED, text)
