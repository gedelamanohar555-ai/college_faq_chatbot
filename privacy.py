"""Privacy protection module for detecting and blocking personal/sensitive data.

Ensures the chatbot never collects, logs, or processes personal details such as
Aadhaar numbers, passwords, OTPs, PAN numbers, bank details, emails, or phone numbers.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import List


# Compiled patterns for common PII in India / college contexts
_PATTERNS: List[tuple[str, re.Pattern[str]]] = [
    ("Aadhaar number", re.compile(r"\b\d{4}[\s-]?\d{4}[\s-]?\d{4}\b")),
    ("PAN number", re.compile(r"\b[A-Z]{5}\d{4}[A-Z]\b", re.IGNORECASE)),
    ("Phone number", re.compile(r"(?:\+91[\s-]?)?\b[6-9]\d{9}\b")),
    ("Email address", re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")),
    ("Bank/account number", re.compile(r"\b\d{9,18}\b")),
    (
        "Credential / Password / OTP",
        re.compile(
            r"\b(?:password|passcode|passwd|pwd|otp|cvv|atm\s*pin|pin)\s*(?:is|=|:)\s*\S+"
            r"|\b(?:otp|cvv|atm\s*pin)\s+\d{3,8}\b",
            re.IGNORECASE,
        ),
    ),
    (
        "Aadhaar mention with digits",
        re.compile(r"(?:aadhaar|aadhar|uid|ఆధార్)[^\d]{0,15}\d{4,}", re.IGNORECASE),
    ),
    (
        "Password/OTP value mention",
        re.compile(r"(?:పాస్‌వర్డ్|పాస్వర్డ్|ఓటీపీ)\s*(?:is|=|:)?\s*(?:\d{3,}|[A-Za-z0-9@#\$%!\-_]{4,})", re.IGNORECASE),
    ),
]


@dataclass(frozen=True)
class PrivacyCheckResult:
    contains_pii: bool
    detected_types: List[str]
    redacted_text: str


def check_for_pii(text: str) -> PrivacyCheckResult:
    """Inspect user input for potential personal or sensitive information."""
    detected: List[str] = []
    redacted = text

    for label, pattern in _PATTERNS:
        if pattern.search(text):
            detected.append(label)
            redacted = pattern.sub(f"[REDACTED {label.upper()}]", redacted)

    return PrivacyCheckResult(
        contains_pii=bool(detected),
        detected_types=detected,
        redacted_text=redacted,
    )


def sanitize_for_log(text: str, max_length: int = 160) -> str | None:
    """Return a safe text snippet for anonymous unanswered-query logging, or None if PII detected."""
    result = check_for_pii(text)
    if result.contains_pii:
        return None
    cleaned = " ".join(text.strip().split())
    if not cleaned:
        return None
    return cleaned[:max_length]
