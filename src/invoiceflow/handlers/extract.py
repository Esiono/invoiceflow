"""Lambda: extract one uploaded invoice and store the result in DynamoDB.

Called by Step Functions with {"bucket": ..., "key": "inbox/...", "etag": ...}.
Returns a small summary with no personal data: {"invoice_id", "status", "cost_usd", ...}.

Statuses:
- extracted     the invoice passed every critical rule
- needs_review  a human must check it: critical rule failed, the model could not produce
                an invoice, or the XML is invalid
- skipped       nothing to do: not a PDF/XML, or a PDF whose CFDI XML is also in the inbox
- processing    claimed by a running Lambda
- failed        infrastructure error: this handler releases its claim as failed before it
                raises, so the same file can be processed again

Idempotency: an invoice is identified by its S3 key + ETag (the content hash S3 reports).
The Lambda first *claims* it with a conditional write, and only then reads and extracts it.
A duplicate event or a retry of a finished invoice finds the claim and stops, so Claude is
never paid twice for the same file.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import PurePosixPath
from typing import Any
from urllib.parse import unquote_plus

from botocore.exceptions import ClientError

from invoiceflow.extraction.cfdi_xml import CfdiParseError, parse_cfdi_bytes
from invoiceflow.extraction.result import Extraction, ExtractionFailed
from invoiceflow.guardrails.redact import redact
from invoiceflow.validation.rules import has_critical, validate

log = logging.getLogger()
log.setLevel(logging.INFO)

SUPPORTED = {".pdf", ".xml"}
# A claim older than this is from a Lambda that crashed or timed out (timeout is 2 minutes),
# so it may be taken over.
STALE_CLAIM = timedelta(minutes=15)


class ProcessingError(RuntimeError):
    """What the workflow sees when extraction fails: the error's type name and nothing else.

    Step Functions keeps an error's message in the run history (90 days) and Lambda prints it
    in the log. A library's message can quote invoice values (a validation error can repeat the
    value it rejected), so the original message never leaves this function. A redacted copy is
    logged for debugging, and `from None` drops the original from the traceback.
    """


@dataclass
class Deps:
    s3: Any
    table: Any
    extractor: Callable[[], Any]  # built only when a PDF needs Claude


def invoice_id(key: str, etag: str) -> str:
    """Same file content at the same key -> same ID, so duplicates are recognized."""
    return hashlib.sha256(f"{key}#{etag}".encode()).hexdigest()[:32]


def _now() -> datetime:
    return datetime.now(UTC)


def _claim(table: Any, iid: str, key: str, etag: str) -> dict[str, Any] | None:
    """Conditional write: returns None if we own the invoice now, else the existing item."""
    now = _now()
    try:
        table.put_item(
            Item={
                "invoice_id": iid,
                "status": "processing",
                "source_key": key,
                "etag": etag,
                "claimed_at": now.isoformat(),
            },
            ConditionExpression=(
                "attribute_not_exists(invoice_id) OR #s = :failed "
                "OR (#s = :processing AND claimed_at < :stale)"
            ),
            ExpressionAttributeNames={"#s": "status"},
            ExpressionAttributeValues={
                ":failed": "failed",
                ":processing": "processing",
                ":stale": (now - STALE_CLAIM).isoformat(),
            },
        )
        return None
    except ClientError as exc:
        if exc.response["Error"]["Code"] != "ConditionalCheckFailedException":
            raise
        return table.get_item(Key={"invoice_id": iid})["Item"]


def _exists(s3: Any, bucket: str, key: str) -> bool:
    try:
        s3.head_object(Bucket=bucket, Key=key)
        return True
    except ClientError as exc:
        if exc.response["Error"]["Code"] in ("404", "NoSuchKey", "NotFound"):
            return False
        raise


def _resolve_key(s3: Any, bucket: str, key: str) -> str:
    """S3 event keys can arrive URL-encoded ("factura+1.pdf" for "factura 1.pdf")."""
    if _exists(s3, bucket, key) or unquote_plus(key) == key:
        return key
    return unquote_plus(key)


def _finish(table: Any, iid: str, fields: dict[str, Any]) -> None:
    fields = {**fields, "updated_at": _now().isoformat()}
    names = {f"#{k}": k for k in fields}
    values = {f":{k}": v for k, v in fields.items()}
    table.update_item(
        Key={"invoice_id": iid},
        UpdateExpression="SET " + ", ".join(f"#{k} = :{k}" for k in fields),
        ExpressionAttributeNames=names,
        ExpressionAttributeValues=values,
    )


def _result_fields(extraction: Extraction) -> dict[str, Any]:
    inv = extraction.invoice
    issues = validate(inv)
    codes = [i.code for i in issues]
    if extraction.instructions_detected:
        codes.append("INSTRUCTIONS_IN_DOCUMENT")
    review = has_critical(issues) or extraction.instructions_detected
    return {
        "status": "needs_review" if review else "extracted",
        "country": inv.country,
        "currency": inv.currency,
        "total": str(inv.total),  # money as an exact string, the same as in the Invoice JSON
        "issue_date": inv.issue_date.isoformat(),
        "invoice": inv.model_dump_json(),
        "issues": codes,
        "cost_usd": str(extraction.cost_usd),
        "model": extraction.model,
        "attempts": extraction.attempts,
    }


def _extract(deps: Deps, bucket: str, key: str, etag: str, suffix: str) -> dict[str, Any]:
    """Read the file and extract it. Model and XML problems become needs_review, not errors."""
    if suffix == ".pdf" and _exists(deps.s3, bucket, key[: -len(suffix)] + ".xml"):
        # The CFDI XML is the legal record: it is read exactly and for free, so skip the PDF.
        return {"status": "skipped", "reason": "xml_in_inbox"}
    # IfMatch: read exactly the version we claimed, even if the file was replaced since.
    data = deps.s3.get_object(Bucket=bucket, Key=key, IfMatch=etag)["Body"].read()
    try:
        if suffix == ".xml":
            return _result_fields(Extraction(parse_cfdi_bytes(data), model="cfdi-xml"))
        return _result_fields(deps.extractor().extract(data))
    except CfdiParseError as exc:
        return {"status": "needs_review", "reason": exc.code}
    except ExtractionFailed as exc:
        return {
            "status": "needs_review",
            "reason": "extraction_failed",
            "cost_usd": str(exc.cost_usd),
            "attempts": exc.attempts,
        }


def process(event: dict[str, Any], deps: Deps) -> dict[str, Any]:
    bucket, key, etag = event["bucket"], event["key"], event["etag"].strip('"')
    suffix = PurePosixPath(key).suffix.lower()
    if suffix not in SUPPORTED:
        return {"status": "skipped", "reason": "unsupported_type"}

    key = _resolve_key(deps.s3, bucket, key)
    iid = invoice_id(key, etag)
    existing = _claim(deps.table, iid, key, etag)
    if existing is not None:
        return {"invoice_id": iid, "status": existing["status"], "duplicate": True}

    try:
        fields = _extract(deps, bucket, key, etag, suffix)
    except Exception as exc:
        # Infrastructure error (S3, DynamoDB, the model API after SDK retries): release the claim
        # as "failed" so a retry can claim it again, then let the workflow see the error type.
        error = type(exc).__name__
        _finish(deps.table, iid, {"status": "failed", "reason": error})
        log.error(
            json.dumps(
                {"invoice_id": iid, "status": "failed", "error": error, "detail": redact(str(exc))}
            )
        )
        raise ProcessingError(error) from None
    _finish(deps.table, iid, fields)

    summary = {
        "invoice_id": iid,
        "status": fields["status"],
        "reason": fields.get("reason", ""),
        "cost_usd": fields.get("cost_usd", "0"),
        "model": fields.get("model", ""),
        "attempts": fields.get("attempts", 0),
        "issues": fields.get("issues", []),
    }
    # IDs, status, cost and issue codes only: no names, tax IDs, amounts or file names.
    log.info(json.dumps(summary))
    return summary


_deps: Deps | None = None


def make_extractor(provider: str) -> Any:
    """Claude extractor for the chosen provider (ADR-0010).

    - "anthropic" (default): the Claude API. The key is read once per container from SSM
      SecureString, using the Lambda's IAM role; it never appears in code, Terraform or logs.
    - "bedrock": Claude on Bedrock through the role, no key at all. Switch back here when AWS
      enables Claude 5.x models on Bedrock for this account.
    """
    from invoiceflow import config
    from invoiceflow.extraction.claude_extract import (
        DEFAULT_FALLBACK_TIER,
        DEFAULT_TIER,
        ClaudeExtractor,
    )
    from invoiceflow.llm.client import make_client

    if provider == "bedrock":
        client = make_client("bedrock", aws_region=config.aws_region())
    elif provider == "anthropic":
        client = make_client("anthropic", api_key=config.anthropic_api_key())
    else:
        raise ValueError(f"LLM_PROVIDER must be 'anthropic' or 'bedrock', not {provider!r}")
    return ClaudeExtractor(client, provider, DEFAULT_TIER, fallback_tier=DEFAULT_FALLBACK_TIER)


def _default_deps() -> Deps:
    import boto3  # imported here so unit tests can inject their own clients

    cache: dict[str, Any] = {}

    def extractor() -> Any:
        # Built on the first PDF and reused: one SSM read per container, not per invoice.
        if "x" not in cache:
            cache["x"] = make_extractor(os.environ.get("LLM_PROVIDER", "anthropic"))
        return cache["x"]

    return Deps(
        s3=boto3.client("s3"),
        table=boto3.resource("dynamodb").Table(os.environ["TABLE_NAME"]),
        extractor=extractor,
    )


def handler(event: dict[str, Any], context: Any) -> dict[str, Any]:
    """Lambda entry point. Clients are created once per container and reused."""
    global _deps
    if _deps is None:
        _deps = _default_deps()
    return process(event, _deps)
