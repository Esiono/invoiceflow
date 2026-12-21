"""M6 building blocks: signed links, audit chain, vendor map, bill writer. No AWS, no Intuit."""

from datetime import date
from decimal import Decimal

import boto3
import pytest
from moto import mock_aws

from invoiceflow.agent import proposal as P
from invoiceflow.agent.books import FakeBooks, Vendor
from invoiceflow.agent.proposal import Proposal, ProposedLine, build_proposal
from invoiceflow.agent.qbo import QboAuth
from invoiceflow.agent.qbo_writer import bill_payload, create_bill
from invoiceflow.agent.vendor_map import MappedBooks, VendorMap
from invoiceflow.approvals.links import link, new_approval_id, sign, verify
from invoiceflow.audit.chain import AuditLog
from invoiceflow.extraction.schema import Invoice, LineItem

KEY = b"test-key"


# ---- signed links ----------------------------------------------------------------------


def test_signature_round_trip_and_tampering():
    aid = new_approval_id()
    sig = sign(aid, "approve", KEY)
    assert verify(aid, "approve", sig, KEY)
    assert not verify(aid, "reject", sig, KEY)  # can't turn an approve link into a reject
    assert not verify(aid + "x", "approve", sig, KEY)
    assert not verify(aid, "approve", sig, b"other-key")
    assert not verify(aid, "delete", sig, KEY)
    assert not verify(aid, "approve", "", KEY)


def test_link_has_id_action_signature_and_no_token():
    url = link("https://x.lambda-url.us-east-2.on.aws/", "abc", "approve", KEY)
    assert url.startswith("https://x.lambda-url.us-east-2.on.aws/?id=abc&action=approve&sig=")
    assert "token" not in url


def test_approval_ids_are_unique():
    assert len({new_approval_id() for _ in range(1000)}) == 1000


# ---- audit chain -----------------------------------------------------------------------


@pytest.fixture
def ddb():
    with mock_aws():
        res = boto3.resource("dynamodb", region_name="us-east-2")
        audit = res.create_table(
            TableName="audit",
            KeySchema=[
                {"AttributeName": "invoice_id", "KeyType": "HASH"},
                {"AttributeName": "seq", "KeyType": "RANGE"},
            ],
            AttributeDefinitions=[
                {"AttributeName": "invoice_id", "AttributeType": "S"},
                {"AttributeName": "seq", "AttributeType": "N"},
            ],
            BillingMode="PAY_PER_REQUEST",
        )
        vmap = res.create_table(
            TableName="vendor-map",
            KeySchema=[{"AttributeName": "tax_id", "KeyType": "HASH"}],
            AttributeDefinitions=[{"AttributeName": "tax_id", "AttributeType": "S"}],
            BillingMode="PAY_PER_REQUEST",
        )
        yield audit, vmap


def test_chain_verifies_and_detects_an_edited_event(ddb):
    audit, _ = ddb
    log = AuditLog(audit, now=lambda: "2026-12-10T00:00:00+00:00")
    for event in ("extracted", "proposed", "emailed", "approved", "written"):
        log.append("inv1", event, {"model": "haiku"})
    assert log.verify("inv1").ok and log.verify("inv1").events == 5

    audit.update_item(  # someone rewrites history: event 1 now says "rejected"
        Key={"invoice_id": "inv1", "seq": 1},
        UpdateExpression="SET event = :e",
        ExpressionAttributeValues={":e": "rejected"},
    )
    result = log.verify("inv1")
    assert not result.ok and result.broken_at == 1


def test_chain_detects_a_deleted_event(ddb):
    audit, _ = ddb
    log = AuditLog(audit)
    for event in ("extracted", "proposed", "approved"):
        log.append("inv2", event)
    audit.delete_item(Key={"invoice_id": "inv2", "seq": 1})
    assert log.verify("inv2").broken_at == 1


def test_chain_cannot_fork(ddb):
    audit, _ = ddb
    log = AuditLog(audit)
    log.append("inv3", "extracted")
    audit.put_item(
        Item={
            "invoice_id": "inv3",
            "seq": 1,
            "event": "x",
            "at": "",
            "data": "{}",
            "prev": "",
            "hash": "",
        }
    )
    with pytest.raises(audit.meta.client.exceptions.ConditionalCheckFailedException):
        # a writer that read before the other one wrote tries seq 1 too
        log._events = lambda _id: [{"seq": 0, "hash": "h"}]  # type: ignore[method-assign]
        log.append("inv3", "proposed")


# ---- vendor map ------------------------------------------------------------------------


def invoice():
    item = LineItem(
        description="Flete",
        quantity=Decimal(1),
        unit_price=Decimal("100.00"),
        amount=Decimal("100.00"),
    )
    return Invoice(
        country="MX",
        uuid=None,
        issuer_tax_id="ACM010203AB1",
        issuer_name="ACME",
        receiver_tax_id="",
        receiver_name="Us",
        issue_date=date(2026, 12, 1),
        currency="MXN",
        subtotal=Decimal("100.00"),
        tax_total=Decimal("16.00"),
        total=Decimal("116.00"),
        line_items=[item],
    )


ANSWER = {
    "decision": "propose",
    "vendor_id": "V1",
    "reason": "",
    "lines": [{"description": "Flete", "amount": "100.00", "account_id": "62"}],
}


def test_approval_turns_unverified_into_verified(ddb):
    _, table = ddb
    books = FakeBooks(vendors=[Vendor("V1", "Acme", "XXXXX", "MX")])  # masked, nothing visible
    vmap = VendorMap(table)

    before = build_proposal(ANSWER, invoice(), MappedBooks(books, vmap))
    assert P.VENDOR_TAX_ID_UNVERIFIED in before.issues

    vmap.record("ACM-010203-AB1", "V1", approved_by="eduardo")  # what an approval does
    after = build_proposal(ANSWER, invoice(), MappedBooks(books, vmap))
    assert after.status == "proposed", after.issues


def test_mapped_vendor_is_found_by_tax_id_even_with_a_different_name(ddb):
    _, table = ddb
    books = FakeBooks(vendors=[Vendor("V1", "Totally Different Name", "", "MX")])
    vmap = VendorMap(table)
    vmap.record("ACM010203AB1", "V1", approved_by="eduardo")
    hits = MappedBooks(books, vmap).search_vendors("ACM010203AB1")
    assert [v.id for v in hits] == ["V1"] and hits[0].tax_id == "ACM010203AB1"


def test_a_mapped_tax_id_still_catches_a_lookalike(ddb):
    _, table = ddb
    books = FakeBooks(vendors=[Vendor("V1", "Acme", "", "MX")])
    vmap = VendorMap(table)
    vmap.record("ACM010203AB1", "V1", approved_by="eduardo")
    other = invoice().model_copy(update={"issuer_tax_id": "FAL010101ZZ9"})
    result = build_proposal(ANSWER, other, MappedBooks(books, vmap))
    assert P.VENDOR_TAX_ID_MISMATCH in result.issues


class PagedScan:
    def __init__(self, table):
        self.table = table

    def __getattr__(self, name):
        return getattr(self.table, name)

    def scan(self, **kw):
        start = kw.pop("ExclusiveStartKey", None)
        items = sorted(self.table.scan(**kw)["Items"], key=lambda i: i["tax_id"], reverse=True)
        if start is not None:
            return {"Items": items[1:]}
        return {"Items": items[:1], "LastEvaluatedKey": {"tax_id": items[0]["tax_id"]}}


def test_vendor_map_reads_every_page_in_a_stable_order(ddb):
    _, vmap = ddb
    for tax_id in ("BBB010101AB1", "AAA010101AB1"):
        VendorMap(vmap).record(tax_id, "V1", approved_by="email")
    assert VendorMap(PagedScan(vmap)).tax_ids_for("V1") == ["AAA010101AB1", "BBB010101AB1"]


# ---- bill writer -----------------------------------------------------------------------


class FakeSSM:
    values = {
        f"/invoiceflow/dev/qbo/{k}": "v" for k in ("client-id", "client-secret", "refresh-token")
    }

    def get_parameter(self, Name, WithDecryption):
        return {"Parameter": {"Value": self.values[Name]}}

    def put_parameter(self, **_):
        pass


def clean_proposal(**over):
    p = Proposal(
        status="proposed",
        vendor_id="56",
        txn_date="2026-12-01",
        currency="USD",
        ref="6F1A2B3C-4D5E-4F60-8A9B-0C1D2E3F4A5B",
        lines=[
            ProposedLine("Freight", Decimal("100.00"), "7"),
            ProposedLine("Sales tax", Decimal("8.25"), "8"),
        ],
        total=Decimal("108.25"),
    )
    for k, v in over.items():
        setattr(p, k, v)
    return p


def test_bill_payload_maps_lines_and_puts_uuid_in_private_note():
    body = bill_payload(clean_proposal())
    assert body["VendorRef"] == {"value": "56"}
    assert [
        line["AccountBasedExpenseLineDetail"]["AccountRef"]["value"] for line in body["Line"]
    ] == ["7", "8"]
    assert body["PrivateNote"] == "CFDI 6F1A2B3C-4D5E-4F60-8A9B-0C1D2E3F4A5B"


def test_create_bill_sends_request_id_and_returns_bill_id():
    calls = []

    def http(method, url, headers, body):
        calls.append((method, url))
        if "oauth2" in url:
            return {"access_token": "at", "refresh_token": "v", "expires_in": 3600}
        return {"Bill": {"Id": "200"}}

    auth = QboAuth(ssm=FakeSSM(), http=http)
    bill_id = create_bill(clean_proposal(), "a" * 32, auth, "123", http=http)
    assert bill_id == "200"
    assert calls[-1][0] == "POST" and f"requestid={'a' * 32}" in calls[-1][1]


@pytest.mark.parametrize("over", [{"status": "needs_review"}, {"issues": ["POSSIBLE_DUPLICATE"]}])
def test_writer_refuses_anything_not_clean(over):
    auth = QboAuth(ssm=FakeSSM(), http=lambda *a: pytest.fail("must not call QuickBooks"))
    with pytest.raises(ValueError):
        create_bill(clean_proposal(**over), "a" * 32, auth, "123", http=auth.http)


def test_writer_refuses_a_bad_request_id():
    auth = QboAuth(ssm=FakeSSM(), http=lambda *a: pytest.fail("must not call QuickBooks"))
    with pytest.raises(ValueError):
        create_bill(clean_proposal(), "x" * 51, auth, "123", http=auth.http)


# ---- foreign currency (found in the first live write: Intuit fault 2410) ------------------


def recording_http(rate="0.0572"):
    calls = []

    def http(method, url, headers, body):
        calls.append((method, url, body))
        if "oauth2" in url:
            return {"access_token": "at", "refresh_token": "v", "expires_in": 3600}
        if "/exchangerate?" in url:
            return {"ExchangeRate": {"SourceCurrencyCode": "MXN", "Rate": rate}}
        return {"Bill": {"Id": "201"}}

    return http, calls


def test_mxn_bill_carries_quickbooks_own_exchange_rate():
    import json

    http, calls = recording_http()
    auth = QboAuth(ssm=FakeSSM(), http=http)
    create_bill(clean_proposal(currency="MXN"), "b" * 32, auth, "123", http=http)
    rate_call = next(c for c in calls if "/exchangerate?" in c[1])
    assert "sourcecurrencycode=MXN" in rate_call[1] and "asofdate=2026-12-01" in rate_call[1]
    body = json.loads(calls[-1][2])
    assert body["CurrencyRef"] == {"value": "MXN"} and body["ExchangeRate"] == 0.0572


def test_usd_bill_needs_no_rate():
    http, calls = recording_http()
    create_bill(clean_proposal(), "c" * 32, QboAuth(ssm=FakeSSM(), http=http), "123", http=http)
    assert not any("/exchangerate?" in c[1] for c in calls)


def test_missing_rate_stops_the_write_instead_of_guessing():
    from invoiceflow.agent.qbo import QboError

    http, calls = recording_http(rate="0")
    with pytest.raises(QboError) as exc:
        create_bill(
            clean_proposal(currency="MXN"),
            "d" * 32,
            QboAuth(ssm=FakeSSM(), http=http),
            "123",
            http=http,
        )
    assert not exc.value.retryable
    assert not any(c[0] == "POST" and "/bill?" in c[1] for c in calls)


def test_qbo_error_classifies_retry_and_reads_the_fault_code():
    from invoiceflow.agent.qbo import QboError

    rejected = QboError('HTTP 400: {"Fault":{"Error":[{"code":"2410"}]}}', 400)
    assert not rejected.retryable and rejected.fault_code == "2410"
    assert QboError("HTTP 503", 503).retryable and QboError("HTTP 429", 429).retryable


class PagedTable:
    """Wraps a table: records query kwargs and splits results into one-item pages."""

    def __init__(self, table):
        self.table, self.calls = table, []

    def __getattr__(self, name):
        return getattr(self.table, name)

    def query(self, **kw):
        self.calls.append(kw)
        start = kw.pop("ExclusiveStartKey", None)
        items = sorted(self.table.query(**kw)["Items"], key=lambda i: int(i["seq"]))
        if start is not None:
            items = [i for i in items if int(i["seq"]) > int(start["seq"])]
        page = items[:1]
        resp = {"Items": page}
        if len(items) > 1:
            resp["LastEvaluatedKey"] = {"invoice_id": page[0]["invoice_id"], "seq": page[0]["seq"]}
        return resp


def test_chain_reads_are_consistent_and_paged(ddb):
    audit, _ = ddb
    paged = PagedTable(audit)
    log = AuditLog(paged)
    for event in ("proposed", "approval_requested", "approved"):
        log.append("inv4", event)
    assert all(call.get("ConsistentRead") is True for call in paged.calls)
    assert log.verify("inv4").ok and log.verify("inv4").events == 3
    assert log.has_event("inv4", "approved") and not log.has_event("inv4", "written")
