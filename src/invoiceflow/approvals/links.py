"""Signed approval links (ADR-0013 §2).

A link carries an approval ID and an action, plus an HMAC-SHA256 signature made with a secret
key from SSM. The Step Functions task token never leaves our database: whoever holds the token
can resume the workflow, so it must not sit in an inbox or a browser history.
"""

from __future__ import annotations

import hashlib
import hmac
import secrets
import urllib.parse

ACTIONS = frozenset({"approve", "reject"})


def new_approval_id() -> str:
    """128 random bits: can't be guessed or enumerated."""
    return secrets.token_urlsafe(16)


def sign(approval_id: str, action: str, key: bytes) -> str:
    if action not in ACTIONS:
        raise ValueError(f"unknown action {action!r}")
    return hmac.new(key, f"{approval_id}:{action}".encode(), hashlib.sha256).hexdigest()


def verify(approval_id: str, action: str, signature: str, key: bytes) -> bool:
    """Constant-time comparison, so response timing reveals nothing about the right signature."""
    if action not in ACTIONS or not approval_id or not signature:
        return False
    # Bytes, not str: compare_digest raises TypeError on non-ASCII text.
    return hmac.compare_digest(sign(approval_id, action, key).encode(), signature.encode())


def link(base_url: str, approval_id: str, action: str, key: bytes) -> str:
    query = urllib.parse.urlencode(
        {"id": approval_id, "action": action, "sig": sign(approval_id, action, key)}
    )
    return f"{base_url.rstrip('/')}/?{query}"
