"""M6 approval flow end to end, with emulated DynamoDB and fakes for Claude, SES, Step Functions
and QuickBooks. No network, no cost."""

import json
import urllib.parse
from datetime import date
from decimal import Decimal

import boto3
import pytest
from moto import mock_aws

from invoiceflow.agent import proposal as P
from invoiceflow.agent.books import Bill, FakeBooks, Vendor
from invoiceflow.agent.proposal import build_proposal
from invoiceflow.agent.vendor_map import MappedBooks, VendorMap
from invoiceflow.audit.chain import AuditLog
from invoiceflow.extraction.schema import Invoice, LineItem
from invoiceflow.handlers import approval_flow as F

KEY = b"k"
URL = "https://approve.example/"
UUID = "6F1A2B3C-4D5E-4F60-8A9B-0C1D2E3F4A5B"


def invoice(**over):
    item = LineItem(
        description="Flete",
        quantity=Decimal(1),
        unit_price=Decimal("100.00"),
        amount=Decimal("100.00"),
    )
    data = dict(
        country="MX",
        uuid=UUID,
        issuer_tax_id="ACM010203AB1",
        issuer_name="ACME",
        receiver_tax_id="XEXX010101000",
        receiver_name="Border Imports LLC",
        issue_date=date(2026, 12, 1),
        currency="MXN",
        subtotal=Decimal("100.00"),
        tax_total=Decimal("16.00"),
        total=Decimal("116.00"),
        line_items=[item],
    )
    data.update(over)
    return Invoice(**data)


ANSWER = {
    "decision": "propose",
    "vendor_id": "V1",
    "reason": "usual freight vendor",
    "lines": [{"description": "Flete", "amount": "100.00", "account_id": "62"}],
}


class FakeAgent:
    def __init__(self, books):
        self.books = books

    def propose(self, inv):
        return build_proposal(ANSWER, inv, self.books)


class FakeSES:
    def __init__(self):
        self.sent = []

    def send_email(self, **kw):
        self.sent.append(kw)


class FakeSFN:
    def __init__(self):
        self.calls = []

    def send_task_success(self, **kw):
        self.calls.append(("success", kw))

    def send_task_failure(self, **kw):
        self.calls.append(("failure", kw))


def table(res, name, key, sort=None):
    schema = [{"AttributeName": key, "KeyType": "HASH"}]
    attrs = [{"AttributeName": key, "AttributeType": "S"}]
    if sort:
        schema.append({"AttributeName": sort, "KeyType": "RANGE"})
        attrs.append({"AttributeName": sort, "AttributeType": "N"})
    return res.create_table(
        TableName=name, KeySchema=schema, AttributeDefinitions=attrs, BillingMode="PAY_PER_REQUEST"
    )


@pytest.fixture
def env():
    with mock_aws():
        res = boto3.resource("dynamodb", region_name="us-east-2")
        invoices = table(res, "invoices", "invoice_id")
        vmap = VendorMap(table(res, "vendor-map", "tax_id"))
        writes = []

        def setup(tax_id="ACM010203AB1", bills=()):
            fake = FakeBooks(
                vendors=[Vendor("V1", "Acme Logistica", tax_id, "MX")], bills=list(bills)
            )
            books = MappedBooks(fake, vmap)

            def write_bill(p, rid):
                writes.append((p, rid))
                return "145"

            deps = F.Deps(
                invoices=invoices,
                approvals=table(res, f"approvals-{len(writes)}-{id(fake)}", "approval_id"),
                audit=AuditLog(table(res, f"audit-{id(fake)}", "invoice_id", "seq")),
                vendor_map=vmap,
                books=books,
                agent=FakeAgent(books),
                ses=FakeSES(),
                sfn=FakeSFN(),
                hmac_key=KEY,
                approval_url=URL,
                approver_email="a@example.com",
                write_bill=write_bill,
            )
            invoices.put_item(
                Item={
                    "invoice_id": "inv1",
                    "status": "extracted",
                    "invoice": invoice().model_dump_json(),
                }
            )
            return deps, fake

        yield setup, writes


def links(deps):
    body = deps.ses.sent[-1]["Content"]["Simple"]["Body"]["Html"]["Data"]
    hrefs = [h.split("'")[0] for h in body.split("href='")[1:]]
    return body, [dict(urllib.parse.parse_qsl(urllib.parse.urlparse(h).query)) for h in hrefs]


def get(deps, q):
    return F.approval_web(
        {"requestContext": {"http": {"method": "GET"}}, "queryStringParameters": q}, deps
    )


def post(deps, q):
    return F.approval_web(
        {
            "requestContext": {"http": {"method": "POST"}},
            "body": urllib.parse.urlencode(q),
            "isBase64Encoded": False,
        },
        deps,
    )


def test_happy_path_propose_email_approve_write(env):
    setup, writes = env
    deps, _ = setup()
    assert F.propose({"invoice_id": "inv1"}, deps)["status"] == "awaiting_approval"
    F.request_approval({"invoice_id": "inv1", "task_token": "TOKEN-123"}, deps)

    body, (approve, _reject) = links(deps)
    assert "TOKEN-123" not in body  # the token never leaves the database
    assert approve["action"] == "approve" and approve["sig"]

    page = get(deps, approve)  # opening the link shows the bill; nothing is decided
    assert page["statusCode"] == 200 and "<form method='post'>" in page["body"]
    assert deps.sfn.calls == []

    assert "approved" in post(deps, approve)["body"]
    assert deps.sfn.calls == [
        ("success", {"taskToken": "TOKEN-123", "output": json.dumps({"invoice_id": "inv1"})})
    ]

    out = F.execute({"invoice_id": "inv1"}, deps)
    assert out == {"invoice_id": "inv1", "status": "written", "bill_id": "145"}
    assert writes[0][1] == "inv1"  # requestid = invoice ID
    assert deps.audit.verify("inv1").ok
    events = [i["event"] for i in deps.audit._events("inv1")]
    assert events == ["proposed", "approval_requested", "approved", "written"]


def test_second_click_does_not_decide_again(env):
    setup, _ = env
    deps, _ = setup()
    F.propose({"invoice_id": "inv1"}, deps)
    F.request_approval({"invoice_id": "inv1", "task_token": "T"}, deps)
    _, (approve, reject) = links(deps)
    post(deps, approve)
    assert "Already decided" in post(deps, approve)["body"]
    assert "Already decided" in post(deps, reject)["body"]
    assert len(deps.sfn.calls) == 1


def test_reject_stops_the_workflow_and_marks_the_invoice(env):
    setup, writes = env
    deps, _ = setup()
    F.propose({"invoice_id": "inv1"}, deps)
    F.request_approval({"invoice_id": "inv1", "task_token": "T"}, deps)
    _, (_approve, reject) = links(deps)
    post(deps, reject)
    assert deps.sfn.calls[0][0] == "failure"
    assert deps.invoices.get_item(Key={"invoice_id": "inv1"})["Item"]["status"] == "rejected"
    assert writes == []


@pytest.mark.parametrize("tamper", [{"sig": "0" * 64}, {"action": "reject"}, {"id": "other"}])
def test_tampered_links_are_refused(env, tamper):
    setup, _ = env
    deps, _ = setup()
    F.propose({"invoice_id": "inv1"}, deps)
    F.request_approval({"invoice_id": "inv1", "task_token": "T"}, deps)
    _, (approve, _) = links(deps)
    assert post(deps, approve | tamper)["statusCode"] == 403
    assert deps.sfn.calls == []


def test_unverified_vendor_goes_to_a_person_and_approval_teaches_the_vendor_map(env):
    setup, writes = env
    deps, fake = setup(tax_id="")  # QuickBooks shows no tax ID for the vendor
    out = F.propose({"invoice_id": "inv1"}, deps)
    assert out == {
        "invoice_id": "inv1",
        "status": "awaiting_approval",
        "issues": [P.VENDOR_TAX_ID_UNVERIFIED],
    }
    F.request_approval({"invoice_id": "inv1", "task_token": "T"}, deps)
    body, (approve, _) = links(deps)
    assert "Confirm the vendor" in body
    post(deps, approve)
    assert F.execute({"invoice_id": "inv1"}, deps)["status"] == "written"
    assert deps.vendor_map.vendor_for("ACM010203AB1") == "V1"
    # next invoice from this vendor is verified by code, no warning
    assert build_proposal(ANSWER, invoice(uuid=None), deps.books).status == "proposed"


def test_duplicate_never_reaches_the_approver(env):
    setup, _ = env
    deps, _ = setup(bills=[Bill("B1", "V1", date(2026, 11, 1), Decimal("50"), "MXN", "62", UUID)])
    assert F.propose({"invoice_id": "inv1"}, deps)["status"] == "needs_review"


def test_execute_rechecks_live_books_before_writing(env):
    setup, writes = env
    deps, fake = setup()
    F.propose({"invoice_id": "inv1"}, deps)
    fake.bills.append(Bill("B9", "V1", date(2026, 12, 1), Decimal("116.00"), "MXN", "62"))
    out = F.execute({"invoice_id": "inv1"}, deps)  # someone entered it by hand meanwhile
    assert out["status"] == "needs_review" and P.POSSIBLE_DUPLICATE in out["issues"]
    assert writes == []


def test_execute_retry_after_success_does_not_write_again(env):
    setup, writes = env
    deps, _ = setup()
    F.propose({"invoice_id": "inv1"}, deps)
    F.execute({"invoice_id": "inv1"}, deps)
    F.execute({"invoice_id": "inv1"}, deps)
    assert len(writes) == 1


def test_propose_and_execute_reload_the_books_each_time(env):
    setup, _ = env
    deps, _ = setup()
    refreshed = []
    deps.books.books.refresh = lambda: refreshed.append(1)  # the QuickBooks reader's reload
    F.propose({"invoice_id": "inv1"}, deps)
    F.execute({"invoice_id": "inv1"}, deps)
    assert len(refreshed) == 2


def test_errors_leave_as_type_names_only(env, caplog):
    setup, _ = env
    deps, _ = setup()
    deps.invoices.put_item(Item={"invoice_id": "bad", "invoice": "{not json"})
    with pytest.raises(F.ProcessingError) as exc:
        F.propose({"invoice_id": "bad"}, deps)
    assert str(exc.value) == "ValidationError"
    with pytest.raises(F.ProcessingError, match="InvoiceNotFound"):
        F.execute({"invoice_id": "missing"}, deps)


def test_page_headers_keep_the_signed_link_private(env):
    setup, _ = env
    deps, _ = setup()
    F.propose({"invoice_id": "inv1"}, deps)
    F.request_approval({"invoice_id": "inv1", "task_token": "T"}, deps)
    _, (approve, _) = links(deps)
    headers = get(deps, approve)["headers"]
    assert headers["Referrer-Policy"] == "no-referrer"
    assert headers["Cache-Control"] == "no-store"


def test_a_rejected_write_goes_to_review_without_retries(env):
    from invoiceflow.agent.qbo import QboError

    setup, _ = env
    deps, _ = setup()
    F.propose({"invoice_id": "inv1"}, deps)

    def rejected(p, rid):
        raise QboError('HTTP 400: {"Fault":{"Error":[{"code":"2410"}]}}', 400)

    deps.write_bill = rejected
    out = F.execute({"invoice_id": "inv1"}, deps)  # returns normally: nothing to retry
    assert out["status"] == "needs_review" and out["fault_code"] == "2410"
    events = [i["event"] for i in deps.audit._events("inv1")]
    assert events[-1] == "write_rejected" and deps.audit.verify("inv1").ok


def test_an_intuit_outage_is_retried(env):
    from invoiceflow.agent.qbo import QboError

    setup, _ = env
    deps, _ = setup()
    F.propose({"invoice_id": "inv1"}, deps)

    def outage(p, rid):
        raise QboError("HTTP 503: service unavailable", 503)

    deps.write_bill = outage
    with pytest.raises(F.ProcessingError, match="QboError"):  # Step Functions retries this
        F.execute({"invoice_id": "inv1"}, deps)


def test_execute_retry_after_write_before_status_saved(env):
    """QuickBooks creates the bill, then the Lambda dies before saving bill_id. The retry must
    not mistake the new bill for a duplicate; it repeats the write with the same request ID."""
    setup, _ = env
    deps, fake = setup()
    F.propose({"invoice_id": "inv1"}, deps)
    calls = []
    sent = []

    def write(p, rid):
        sent.append(p)
        assert p.status == "proposed" and not p.issues  # what the real writer requires
        calls.append(rid)
        if len(calls) == 1:
            fake.bills.append(
                Bill("145", "V1", date(2026, 12, 1), Decimal("116.00"), "MXN", "62", UUID)
            )
            raise RuntimeError("the Lambda died after QuickBooks created the bill")
        return "145"  # QuickBooks replays the first result for a repeated requestid

    deps.write_bill = write
    with pytest.raises(F.ProcessingError):
        F.execute({"invoice_id": "inv1"}, deps)
    out = F.execute({"invoice_id": "inv1"}, deps)
    assert out == {"invoice_id": "inv1", "status": "written", "bill_id": "145"}
    assert calls == ["inv1", "inv1"]
    first, second = sent  # the retry writes the same checked proposal
    assert (second.vendor_id, second.lines, second.total) == (
        first.vendor_id,
        first.lines,
        first.total,
    )
    assert second == first
    assert [i["event"] for i in deps.audit._events("inv1")][-1] == "written"
    assert deps.audit.verify("inv1").ok
