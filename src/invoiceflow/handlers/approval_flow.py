"""M6: propose -> ask a person -> write once (ADR-0013). Four Lambda entry points.

The workflow (Step Functions) runs them in order:
  1. propose          claims the invoice for this run, so a second run of the same upload
                      ends here; agent drafts a bill; code checks it
  2. request_approval runs as a callback task: stores the task token, emails Approve/Reject links,
                      and the workflow waits (up to 7 days)
  3. approval_web     the link's page (GET shows the bill) and button (POST decides); records the
                      decision in the audit log, then resumes the workflow with SendTaskSuccess /
                      SendTaskFailure. If the run is gone, the invoice is marked expired only
                      when this approval is over 7 days old and still the invoice's current,
                      undecided one; if Step Functions fails for another reason, the approval
                      is pending again
  4. execute          re-checks against live books, records the vendor map, marks the invoice
                      "writing" and saves the checked proposal, then writes the bill once
                      (a retry in "writing" skips the re-check and repeats that write)

What leaves each Lambda is small and data-free (IDs, statuses, issue codes): Step Functions
keeps step input and output for 90 days.
"""

from __future__ import annotations

import base64
import html
import json
import logging
import os
import time
import urllib.parse
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

from invoiceflow.agent.posting import PostingAgent
from invoiceflow.agent.proposal import Proposal, ProposedLine, build_proposal
from invoiceflow.agent.qbo import QboAuth, QboError, QuickBooksBooks
from invoiceflow.agent.qbo_writer import create_bill
from invoiceflow.agent.vendor_map import MappedBooks, VendorMap
from invoiceflow.approvals.links import link, new_approval_id, verify
from invoiceflow.audit.chain import AuditLog
from invoiceflow.extraction.schema import Invoice
from invoiceflow.guardrails.redact import redact

log = logging.getLogger()
log.setLevel(logging.INFO)

APPROVAL_TTL_SECONDS = 8 * 24 * 3600  # the workflow waits 7 days; the record lives one more
APPROVAL_WAIT_SECONDS = 7 * 24 * 3600  # AskApproval's TimeoutSeconds in workflow.tf
# A Propose claim older than this is from a run that stopped (the Lambda's timeout is shorter),
# so a new upload of the same file may take it over.
STALE_PROPOSE_CLAIM = timedelta(minutes=15)
# Step Functions errors meaning the run is no longer waiting for this token: retrying can't help.
RUN_GONE = {"TaskTimedOut", "TaskDoesNotExist", "InvalidToken"}


class ProcessingError(RuntimeError):
    """Raised with the error's type name only, so no invoice data reaches Step Functions."""


@dataclass
class Deps:
    invoices: Any  # DynamoDB Table resources
    approvals: Any
    audit: AuditLog
    vendor_map: VendorMap
    books: Any  # Books (MappedBooks over QuickBooks)
    agent: Any  # has .propose(invoice) -> Proposal
    ses: Any
    sfn: Any
    hmac_key: bytes
    approval_url: str
    approver_email: str
    write_bill: Any  # (proposal, request_id) -> bill id


# ---- helpers ---------------------------------------------------------------------------


def _now() -> str:
    return datetime.now(UTC).isoformat()


def _load(deps: Deps, invoice_id: str) -> dict[str, Any]:
    item = deps.invoices.get_item(Key={"invoice_id": invoice_id}, ConsistentRead=True).get("Item")
    if not item:
        raise ProcessingError("InvoiceNotFound")
    return item


def _set(deps: Deps, invoice_id: str, fields: dict[str, Any]) -> None:
    names = {f"#{k}": k for k in fields}
    values = {f":{k}": v for k, v in fields.items()}
    deps.invoices.update_item(
        Key={"invoice_id": invoice_id},
        UpdateExpression="SET " + ", ".join(f"#{k} = :{k}" for k in fields),
        ExpressionAttributeNames=names,
        ExpressionAttributeValues=values,
    )


def _claim_proposal(deps: Deps, invoice_id: str, run_id: str) -> bool:
    """Conditional write: one run proposes per invoice. The same run may claim again (a retry or
    a redrive); another run only while the invoice is still unproposed and the claim is stale."""
    now = datetime.now(UTC)
    try:
        deps.invoices.update_item(
            Key={"invoice_id": invoice_id},
            UpdateExpression="SET propose_run = :r, propose_claimed_at = :now",
            ConditionExpression=(
                "propose_run = :r OR (#s = :extracted AND "
                "(attribute_not_exists(propose_run) OR propose_claimed_at < :stale))"
            ),
            ExpressionAttributeNames={"#s": "status"},
            ExpressionAttributeValues={
                ":r": run_id,
                ":now": now.isoformat(),
                ":extracted": "extracted",
                ":stale": (now - STALE_PROPOSE_CLAIM).isoformat(),
            },
        )
    except deps.invoices.meta.client.exceptions.ConditionalCheckFailedException:
        return False
    return True


def _set_if_current(deps: Deps, invoice_id: str, approval_id: str, status: str) -> bool:
    """Set the status only while the invoice still waits for this very approval."""
    try:
        deps.invoices.update_item(
            Key={"invoice_id": invoice_id},
            UpdateExpression="SET #s = :s, updated_at = :t",
            ConditionExpression="#s = :waiting AND approval_id = :a",
            ExpressionAttributeNames={"#s": "status"},
            ExpressionAttributeValues={
                ":s": status,
                ":t": _now(),
                ":waiting": "awaiting_approval",
                ":a": approval_id,
            },
        )
    except deps.invoices.meta.client.exceptions.ConditionalCheckFailedException:
        return False
    return True


def _proposal_from(item: dict[str, Any]) -> Proposal:
    data = json.loads(item["proposal"])
    data["lines"] = [
        ProposedLine(
            line["description"], Decimal(line["amount"]), line["account_id"], line["account_name"]
        )
        for line in data["lines"]
    ]
    data["total"] = Decimal(data["total"])
    data["cost_usd"] = Decimal(data["cost_usd"])
    return Proposal(**data)


def _refresh_books(deps: Deps) -> None:
    """A warm Lambda keeps its books object: reload vendors and accounts for this invocation."""
    refresh = getattr(deps.books, "refresh", None)
    if refresh is not None:
        refresh()


def _guarded(step: str, invoice_id: str, fn):
    """Run a step; on any error log a redacted detail and raise the type name only."""
    try:
        return fn()
    except ProcessingError:
        raise
    except Exception as exc:
        log.error(
            json.dumps(
                {
                    "step": step,
                    "invoice_id": invoice_id,
                    "error": type(exc).__name__,
                    "detail": redact(str(exc)),
                }
            )
        )
        raise ProcessingError(type(exc).__name__) from None


# ---- 1. propose ------------------------------------------------------------------------


def propose(event: dict[str, Any], deps: Deps) -> dict[str, Any]:
    iid = event["invoice_id"]

    def run() -> dict[str, Any]:
        item = _load(deps, iid)
        invoice = Invoice.model_validate_json(item["invoice"])
        # A run started before the workflow sent its ID gets one of its own.
        run_id = event.get("execution_id") or f"unknown-{uuid.uuid4()}"
        if not _claim_proposal(deps, iid, run_id):
            return {"invoice_id": iid, "status": "duplicate_run", "issues": []}
        _refresh_books(deps)
        p = deps.agent.propose(invoice)
        # A clean proposal, or one whose only problem is an unconfirmed vendor, goes to a person.
        ask = p.status == "proposed" or p.needs_only_vendor_confirmation
        status = "awaiting_approval" if ask else "needs_review"
        _set(
            deps,
            iid,
            {
                "status": status,
                "proposal": json.dumps(p.to_dict()),
                "proposal_cost_usd": str(p.cost_usd),
                "updated_at": _now(),
            },
        )
        deps.audit.append(
            iid,
            "proposed",
            {
                "status": p.status,
                "issues": p.issues,
                "model": p.model,
                "prompt": p.prompt,
                "turns": p.turns,
            },
        )
        return {"invoice_id": iid, "status": status, "issues": p.issues}

    return _guarded("propose", iid, run)


# ---- 2. request approval (callback task) -----------------------------------------------


def _identity_html(p: Proposal, issuer_tax_id: str) -> str:
    """What the approver is confirming: whose invoice, and which one."""
    return (
        f"<p>Issuer tax ID: <b>{html.escape(issuer_tax_id or '-')}</b> &middot; "
        f"Reference: {html.escape(p.ref or '-')}</p>"
    )


def _email_html(p: Proposal, approve_url: str, reject_url: str, issuer_tax_id: str = "") -> str:
    rows = "".join(
        f"<tr><td>{html.escape(line.description)}</td><td>{html.escape(line.account_name)}</td>"
        f"<td style='text-align:right'>{line.amount:,.2f}</td></tr>"
        for line in p.lines
    )
    warning = (
        "<p style='color:#b45309'><b>Confirm the vendor:</b> the books show no tax ID for "
        f"{html.escape(p.vendor_name)}, so the match is by name. Approving records this tax "
        "ID for the vendor.</p>"
        if p.needs_only_vendor_confirmation
        else ""
    )
    return (
        f"<h2>Bill to approve: {html.escape(p.vendor_name)}</h2>{warning}"
        f"{_identity_html(p, issuer_tax_id)}"
        f"<p>{html.escape(p.txn_date)} &middot; {p.total:,.2f} {html.escape(p.currency)}</p>"
        f"<table border='1' cellpadding='4'>{rows}</table>"
        f"<p>{html.escape(p.reason)}</p>"
        f"<p><a href='{approve_url}'>Review and approve</a> &nbsp; "
        f"<a href='{reject_url}'>Review and reject</a></p>"
        "<p>Each link opens a page; nothing happens until you press its button.</p>"
    )


def request_approval(event: dict[str, Any], deps: Deps) -> dict[str, Any]:
    iid = event["invoice_id"]

    def run() -> dict[str, Any]:
        item = _load(deps, iid)
        p = _proposal_from(item)
        issuer_tax_id = Invoice.model_validate_json(item["invoice"]).issuer_tax_id
        aid = new_approval_id()
        deps.approvals.put_item(
            Item={
                "approval_id": aid,
                "invoice_id": iid,
                "task_token": event["task_token"],  # stays here; never in the email
                "state": "pending",
                "created_at": _now(),
                "expires_at": int(time.time()) + APPROVAL_TTL_SECONDS,  # DynamoDB TTL
            },
            ConditionExpression="attribute_not_exists(approval_id)",
        )
        approve = link(deps.approval_url, aid, "approve", deps.hmac_key)
        reject = link(deps.approval_url, aid, "reject", deps.hmac_key)
        # Before the email leaves: a click is only recorded for the invoice's current approval.
        _set(deps, iid, {"approval_id": aid, "updated_at": _now()})
        deps.ses.send_email(
            FromEmailAddress=deps.approver_email,
            Destination={"ToAddresses": [deps.approver_email]},
            Content={
                "Simple": {
                    "Subject": {
                        "Data": f"Approve bill: {p.vendor_name} {p.total:,.2f} {p.currency}"
                    },
                    "Body": {"Html": {"Data": _email_html(p, approve, reject, issuer_tax_id)}},
                }
            },
        )
        deps.audit.append(iid, "approval_requested", {"approval_id": aid})
        return {"invoice_id": iid, "approval_id": aid}

    return _guarded("request_approval", iid, run)


# ---- 3. approval page (Lambda function URL) --------------------------------------------


def _page(status: int, title: str, body: str) -> dict[str, Any]:
    doc = (
        "<!doctype html><meta charset='utf-8'><meta name='viewport' "
        "content='width=device-width'><title>InvoiceFlow</title>"
        "<body style='font-family:system-ui;max-width:640px;margin:2rem auto;padding:0 1rem'>"
        f"<h1>{html.escape(title)}</h1>{body}</body>"
    )
    return {
        "statusCode": status,
        "headers": {
            "Content-Type": "text/html; charset=utf-8",
            "Cache-Control": "no-store",
            "Referrer-Policy": "no-referrer",  # the signed link never leaks to other sites
            "X-Frame-Options": "DENY",
        },
        "body": doc,
    }


def _params(event: dict[str, Any]) -> dict[str, str]:
    if event.get("requestContext", {}).get("http", {}).get("method") == "POST":
        raw = event.get("body") or ""
        if event.get("isBase64Encoded"):
            raw = base64.b64decode(raw).decode()
        return {k: v[0] for k, v in urllib.parse.parse_qs(raw).items()}
    return dict(event.get("queryStringParameters") or {})


def approval_web(event: dict[str, Any], deps: Deps) -> dict[str, Any]:
    method = event.get("requestContext", {}).get("http", {}).get("method", "GET")
    q = _params(event)
    aid, action, sig = q.get("id", ""), q.get("action", ""), q.get("sig", "")
    if not verify(aid, action, sig, deps.hmac_key):
        return _page(403, "Link not valid", "<p>This link is not valid.</p>")
    approval = deps.approvals.get_item(Key={"approval_id": aid}).get("Item")
    if not approval:
        return _page(404, "Not found", "<p>This approval no longer exists.</p>")
    if approval["state"] == "expired":
        return _expired_page()
    if approval["state"] != "pending":
        return _page(200, "Already decided", f"<p>This bill was already {approval['state']}.</p>")
    iid = approval["invoice_id"]
    item = _load(deps, iid)
    p = _proposal_from(item)

    if method != "POST":  # GET: show the bill and one button; opening a link changes nothing
        lines = "".join(
            f"<li>{html.escape(line.description)}: {line.amount:,.2f} "
            f"({html.escape(line.account_name)})</li>"
            for line in p.lines
        )
        verb = "Approve" if action == "approve" else "Reject"
        who = _identity_html(p, Invoice.model_validate_json(item["invoice"]).issuer_tax_id)
        form = (
            "<form method='post'>"
            f"<input type='hidden' name='id' value='{html.escape(aid)}'>"
            f"<input type='hidden' name='action' value='{html.escape(action)}'>"
            f"<input type='hidden' name='sig' value='{html.escape(sig)}'>"
            "<button style='font-size:1.2rem;padding:.6rem 1.4rem'>"
            f"{verb} this bill</button></form>"
        )
        return _page(
            200,
            f"{verb}: {p.vendor_name}",
            f"{who}<p>{html.escape(p.txn_date)} &middot; "
            f"<b>{p.total:,.2f} {html.escape(p.currency)}</b></p><ul>{lines}</ul>{form}",
        )

    # POST: decide once. The conditional update means a second click can't decide again.
    decided = "approved" if action == "approve" else "rejected"
    try:
        deps.approvals.update_item(
            Key={"approval_id": aid},
            UpdateExpression="SET #s = :d, decided_at = :t",
            ConditionExpression="#s = :p",
            ExpressionAttributeNames={"#s": "state"},
            ExpressionAttributeValues={":d": decided, ":t": _now(), ":p": "pending"},
        )
    except deps.approvals.meta.client.exceptions.ConditionalCheckFailedException:
        return _page(200, "Already decided", "<p>This bill was already decided.</p>")
    try:
        # The decision goes into the chain before the run resumes: once it resumes, Execute
        # appends to the same chain.
        deps.audit.append(iid, decided, {"approval_id": aid, "via": "email link"})
        if decided == "approved":
            deps.sfn.send_task_success(
                taskToken=approval["task_token"], output=json.dumps({"invoice_id": iid})
            )
        else:
            deps.sfn.send_task_failure(
                taskToken=approval["task_token"], error="Rejected", cause="Rejected by approver"
            )
    except Exception as exc:
        code = getattr(exc, "response", {}).get("Error", {}).get("Code", "")
        if code in RUN_GONE:  # timed out, stopped, or this decision was already accepted
            return _run_gone(deps, iid, aid, approval, decided, code)
        # Anything else may pass: put the approval back so the same link works again.
        log.error(
            json.dumps(
                {"step": "approval_web", "invoice_id": iid, "error": code or type(exc).__name__}
            )
        )
        _set_approval(deps, aid, decided, "pending")
        deps.audit.append(
            iid, "resume_failed", {"approval_id": aid, "error": code or type(exc).__name__}
        )
        return _page(
            503,
            "Try again",
            "<p>The decision could not be passed on. Nothing changed; press the button again "
            "in a minute.</p>",
        )
    if decided == "rejected" and not _set_if_current(deps, iid, aid, "rejected"):
        return _processed_page(_load(deps, iid)["status"])
    return _page(200, f"Bill {decided}", f"<p>Done. The bill was {decided}.</p>")


def _expired_page() -> dict[str, Any]:
    return _page(
        410,
        "Approval expired",
        "<p>This approval is more than 7 days old and the workflow is no longer waiting for "
        "this decision; check the invoice status.</p>",
    )


def _processed_page(status: str) -> dict[str, Any]:
    if status == "awaiting_approval":  # Execute may be about to start
        text = "The workflow is no longer waiting for this decision; check the invoice status."
    else:
        text = f"This decision was already processed; the invoice status is {status}."
    return _page(200, "Check the invoice status", f"<p>{html.escape(text)}</p>")


def _run_gone(
    deps: Deps, iid: str, aid: str, approval: dict[str, Any], decided: str, code: str
) -> dict[str, Any]:
    """Step Functions no longer waits for this token. That can also mean it accepted this very
    decision and the answer was lost, so the invoice is expired only if it provably wasn't."""
    age = datetime.now(UTC) - datetime.fromisoformat(approval["created_at"])
    # A younger approval can't have timed out: leave the invoice alone.
    if age.total_seconds() >= APPROVAL_WAIT_SECONDS and _set_if_current(
        deps, iid, aid, "approval_expired"
    ):
        _set_approval(deps, aid, decided, "expired")
        deps.audit.append(iid, "approval_expired", {"approval_id": aid, "error": code})
        return _expired_page()
    status = _load(deps, iid)["status"]
    log.info(
        json.dumps({"step": "approval_web", "invoice_id": iid, "error": code, "status": status})
    )
    return _processed_page(status)


def _set_approval(deps: Deps, aid: str, expected: str, state: str) -> None:
    """Move an approval from the state this request set to another, and no other way."""
    deps.approvals.update_item(
        Key={"approval_id": aid},
        UpdateExpression="SET #s = :s",
        ConditionExpression="#s = :e",
        ExpressionAttributeNames={"#s": "state"},
        ExpressionAttributeValues={":s": state, ":e": expected},
    )


# ---- 4. execute ------------------------------------------------------------------------


def execute(event: dict[str, Any], deps: Deps) -> dict[str, Any]:
    iid = event["invoice_id"]

    def run() -> dict[str, Any]:
        item = _load(deps, iid)
        if item.get("bill_id"):  # already written: a retry after success
            # The earlier attempt may have saved bill_id and died before its audit event.
            if not deps.audit.has_event(iid, "written"):
                deps.audit.append(iid, "written", {"bill_id": item["bill_id"]})
            return {"invoice_id": iid, "status": "written", "bill_id": item["bill_id"]}
        if item.get("status") == "writing" and item.get("written_proposal"):
            # An earlier attempt got as far as the write and died before saving the result.
            # QuickBooks may already hold the bill, so a re-check would call it a duplicate.
            # Repeat the write with the proposal that passed the re-check, and the same
            # requestid: QuickBooks replays the first result.
            fresh = _proposal_from({"proposal": item["written_proposal"]})
        else:
            old = _proposal_from(item)
            invoice = Invoice.model_validate_json(item["invoice"])
            _refresh_books(deps)
            # The approver confirmed this vendor for this tax ID: record it before re-checking.
            if old.vendor_id and invoice.issuer_tax_id:
                deps.vendor_map.record(invoice.issuer_tax_id, old.vendor_id, approved_by="email")
            # Re-check against live books: they may have changed during the wait.
            fresh = build_proposal(old.answer, invoice, deps.books)
            if fresh.status != "proposed":
                _set(deps, iid, {"status": "needs_review", "updated_at": _now()})
                deps.audit.append(iid, "recheck_failed", {"issues": fresh.issues})
                return {"invoice_id": iid, "status": "needs_review", "issues": fresh.issues}
            # Save what is about to be written, so a retry writes the same thing (see above).
            _set(
                deps,
                iid,
                {
                    "status": "writing",
                    "written_proposal": json.dumps(fresh.to_dict()),
                    "updated_at": _now(),
                },
            )
        try:
            bill_id = deps.write_bill(fresh, iid)  # requestid = invoice ID: written once
        except QboError as exc:
            if exc.retryable:
                raise  # Intuit's side: Step Functions retries, and requestid makes it safe
            # The request itself was rejected: a retry can't help, so a person looks at it.
            _set(deps, iid, {"status": "needs_review", "updated_at": _now()})
            deps.audit.append(iid, "write_rejected", {"fault_code": exc.fault_code})
            return {
                "invoice_id": iid,
                "status": "needs_review",
                "issues": ["QUICKBOOKS_REJECTED"],
                "fault_code": exc.fault_code,
            }
        _set(deps, iid, {"status": "written", "bill_id": bill_id, "updated_at": _now()})
        deps.audit.append(iid, "written", {"bill_id": bill_id})
        return {"invoice_id": iid, "status": "written", "bill_id": bill_id}

    return _guarded("execute", iid, run)


# ---- Lambda entry points ---------------------------------------------------------------
# Each Lambda builds only what its step uses, so each role needs only its own secrets
# (the approval page never reads the Anthropic key or QuickBooks credentials).

_cache: dict[str, Deps] = {}


def _build(step: str) -> Deps:
    import boto3

    ddb = boto3.resource("dynamodb")
    ssm = boto3.client("ssm")
    env = os.environ
    deps = Deps(
        invoices=ddb.Table(env["TABLE_NAME"]),
        approvals=ddb.Table(env["APPROVALS_TABLE"]),
        audit=AuditLog(ddb.Table(env["AUDIT_TABLE"])),
        vendor_map=VendorMap(ddb.Table(env["VENDOR_MAP_TABLE"])),
        books=None,
        agent=None,
        ses=None,
        sfn=None,
        hmac_key=b"",
        approval_url=env.get("APPROVAL_URL", ""),
        approver_email=env.get("APPROVER_EMAIL", ""),
        write_bill=None,
    )
    if step in ("propose", "execute"):
        realm = env["QBO_REALM_ID"]
        auth = QboAuth(ssm=ssm)
        deps.books = MappedBooks(QuickBooksBooks(auth=auth, realm_id=realm), deps.vendor_map)
        deps.write_bill = lambda p, rid: create_bill(p, rid, auth, realm)
    if step == "propose":
        from invoiceflow import config
        from invoiceflow.llm.client import make_client

        client = make_client("anthropic", api_key=config.anthropic_api_key())
        deps.agent = PostingAgent(client=client, provider="anthropic", books=deps.books)
    if step in ("request_approval", "approval_web"):
        param = ssm.get_parameter(Name=env["APPROVAL_KEY_PARAM"], WithDecryption=True)
        deps.hmac_key = param["Parameter"]["Value"].encode()
    if step == "request_approval":
        deps.ses = boto3.client("sesv2")
    if step == "approval_web":
        deps.sfn = boto3.client("stepfunctions")
    return deps


def _get(step: str) -> Deps:
    if step not in _cache:
        _cache[step] = _build(step)
    return _cache[step]


def propose_handler(event: dict[str, Any], context: Any) -> dict[str, Any]:
    return propose(event, _get("propose"))


def request_approval_handler(event: dict[str, Any], context: Any) -> dict[str, Any]:
    return request_approval(event, _get("request_approval"))


def approval_web_handler(event: dict[str, Any], context: Any) -> dict[str, Any]:
    return approval_web(event, _get("approval_web"))


def execute_handler(event: dict[str, Any], context: Any) -> dict[str, Any]:
    return execute(event, _get("execute"))
