"""Remove identifying values from text before it goes to logs or error messages.

What it catches (by pattern): UUIDs (CFDI folio fiscal), emails, Mexican RFCs, US EINs, phone
numbers, and long digit runs (bank, card or account numbers).

What it cannot catch: names and addresses have no fixed pattern. That's why the code never
logs invoice content in the first place; this is the second line of defense for text we don't
control, such as an exception message from a library.
"""

from __future__ import annotations

import re

# Order matters: the most specific patterns run first, so a UUID's digits are not taken
# for a phone number, and an unbroken run of 8+ digits is labeled as an account number.
_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "[UUID]",
        re.compile(
            r"\b[0-9A-Fa-f]{8}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{12}\b"
        ),
    ),
    ("[EMAIL]", re.compile(r"\b[\w.+-]+@[\w-]+(?:\.[\w-]+)+\b")),
    ("[RFC]", re.compile(r"\b[A-ZÑ&]{3,4}\d{6}[A-Z0-9]{3}\b", re.IGNORECASE)),
    ("[EIN]", re.compile(r"\b\d{2}-\d{7}\b")),
    ("[NUMBER]", re.compile(r"\b\d{8,}\b")),
    (
        "[PHONE]",
        re.compile(r"(?<!\w)\+?\d{1,3}?[\s.-]?\(?\d{2,3}\)?[\s.-]?\d{3,4}[\s.-]?\d{4}(?!\w)"),
    ),
)


def redact(text: str, max_len: int = 300) -> str:
    """Replace identifying values with placeholders, then cut to max_len characters."""
    for placeholder, pattern in _PATTERNS:
        text = pattern.sub(placeholder, text)
    return text[:max_len]
