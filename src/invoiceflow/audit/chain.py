"""Hash-chained audit log (ADR-0013 §6).

Each event for an invoice is one DynamoDB item keyed by (invoice_id, seq). It stores the SHA-256
of the previous event, and its own hash covers that value plus its own content. Editing or
deleting an old event breaks every hash after it, and `verify` says where.

Two writers can't fork the chain: the put is conditional on (invoice_id, seq) not existing, so
the second writer of the same seq fails and must re-read.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

GENESIS = "0" * 64


def _digest(prev_hash: str, invoice_id: str, seq: int, event: str, at: str, data: dict) -> str:
    body = json.dumps(
        {
            "prev": prev_hash,
            "invoice_id": invoice_id,
            "seq": seq,
            "event": event,
            "at": at,
            "data": data,
        },
        sort_keys=True,
        separators=(",", ":"),
        default=str,
    )
    return hashlib.sha256(body.encode()).hexdigest()


@dataclass(frozen=True)
class Verification:
    ok: bool
    events: int
    broken_at: int | None = None  # first seq whose hash doesn't match


class AuditLog:
    def __init__(self, table: Any, now=lambda: datetime.now(UTC).isoformat()) -> None:
        self.table, self.now = table, now

    def _events(self, invoice_id: str) -> list[dict[str, Any]]:
        from boto3.dynamodb.conditions import Key

        # Strongly consistent: an append must see the event another function wrote a moment ago,
        # or it would pick a seq that is taken and fail.
        kwargs: dict[str, Any] = {
            "KeyConditionExpression": Key("invoice_id").eq(invoice_id),
            "ConsistentRead": True,
        }
        items: list[dict[str, Any]] = []
        while True:
            resp = self.table.query(**kwargs)
            items.extend(resp["Items"])
            if "LastEvaluatedKey" not in resp:
                break
            kwargs["ExclusiveStartKey"] = resp["LastEvaluatedKey"]
        return sorted(items, key=lambda i: int(i["seq"]))

    def has_event(self, invoice_id: str, event: str) -> bool:
        return any(i["event"] == event for i in self._events(invoice_id))

    def append(self, invoice_id: str, event: str, data: dict[str, Any] | None = None) -> str:
        """Add one event; returns its hash. Data must hold no secrets or personal data."""
        data = data or {}
        events = self._events(invoice_id)
        prev = events[-1]["hash"] if events else GENESIS
        seq = len(events)
        at = self.now()
        digest = _digest(prev, invoice_id, seq, event, at, data)
        self.table.put_item(
            Item={
                "invoice_id": invoice_id,
                "seq": seq,
                "event": event,
                "at": at,
                "data": json.dumps(data, sort_keys=True, default=str),
                "prev": prev,
                "hash": digest,
            },
            ConditionExpression="attribute_not_exists(seq)",
        )
        return digest

    def verify(self, invoice_id: str) -> Verification:
        prev = GENESIS
        events = self._events(invoice_id)
        for expected_seq, item in enumerate(events):
            seq = int(item["seq"])
            data = json.loads(item["data"])
            digest = _digest(prev, invoice_id, seq, item["event"], item["at"], data)
            if seq != expected_seq or item["prev"] != prev or item["hash"] != digest:
                return Verification(False, len(events), expected_seq)
            prev = item["hash"]
        return Verification(True, len(events))
