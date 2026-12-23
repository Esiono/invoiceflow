"""Lambda handler against emulated S3 and DynamoDB (moto): no AWS account, no cost."""

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import boto3
import pytest
from moto import mock_aws

from invoiceflow.evaluation.synthetic import generate, generate_us
from invoiceflow.extraction.cfdi_xml import parse_cfdi_file
from invoiceflow.extraction.result import Extraction, ExtractionFailed
from invoiceflow.extraction.schema import Invoice
from invoiceflow.handlers.extract import Deps, ProcessingError, invoice_id, process

BUCKET, TABLE = "inbox-test", "invoices-test"


@pytest.fixture(scope="module")
def docs(tmp_path_factory) -> dict[str, Path]:
    root = tmp_path_factory.mktemp("docs")
    generate(root / "mx", n=1, seed=3)
    generate_us(root / "us", n=1, seed=3)
    return {
        "mx_xml": root / "mx" / "syn-0000.xml",
        "mx_pdf": root / "mx" / "syn-0000.pdf",
        "us_pdf": root / "us" / "us-0000.pdf",
        "us_json": root / "us" / "us-0000.json",
    }


class FakeExtractor:
    """Stands in for Claude: returns a fixed invoice and counts calls."""

    def __init__(self, invoice: Invoice | None = None, fail: bool = False) -> None:
        self.invoice, self.fail, self.calls = invoice, fail, 0

    def extract(self, data: bytes) -> Extraction:
        self.calls += 1
        assert data.startswith(b"%PDF")
        if self.fail:
            raise ExtractionFailed("all attempts failed", Decimal("0.001"), attempts=2)
        return Extraction(self.invoice, Decimal("0.00055"), "haiku", 1)


@pytest.fixture
def aws():
    with mock_aws():
        s3 = boto3.client("s3", region_name="us-east-2")
        s3.create_bucket(
            Bucket=BUCKET, CreateBucketConfiguration={"LocationConstraint": "us-east-2"}
        )
        ddb = boto3.resource("dynamodb", region_name="us-east-2")
        table = ddb.create_table(
            TableName=TABLE,
            KeySchema=[{"AttributeName": "invoice_id", "KeyType": "HASH"}],
            AttributeDefinitions=[{"AttributeName": "invoice_id", "AttributeType": "S"}],
            BillingMode="PAY_PER_REQUEST",
        )
        yield s3, table


def upload(s3, path: Path, key: str) -> dict:
    etag = s3.put_object(Bucket=BUCKET, Key=key, Body=path.read_bytes())["ETag"]
    return {"bucket": BUCKET, "key": key, "etag": etag}


def deps(aws, extractor: FakeExtractor) -> Deps:
    s3, table = aws
    return Deps(s3=s3, table=table, extractor=lambda: extractor)


def test_cfdi_xml_is_parsed_without_calling_claude(aws, docs):
    claude = FakeExtractor()
    event = upload(aws[0], docs["mx_xml"], "inbox/syn-0000.xml")
    out = process(event, deps(aws, claude))
    assert out["status"] == "extracted" and out["model"] == "cfdi-xml"
    assert out["cost_usd"] == "0" and claude.calls == 0
    item = aws[1].get_item(Key={"invoice_id": out["invoice_id"]})["Item"]
    assert item["country"] == "MX" and item["status"] == "extracted"
    assert Invoice.model_validate_json(item["invoice"]) == parse_cfdi_file(docs["mx_xml"])


def test_us_pdf_goes_to_claude_and_result_is_stored(aws, docs):
    truth = Invoice.model_validate_json(docs["us_json"].read_bytes())
    claude = FakeExtractor(truth)
    out = process(upload(aws[0], docs["us_pdf"], "inbox/us-0000.pdf"), deps(aws, claude))
    assert (out["status"], out["cost_usd"], claude.calls) == ("extracted", "0.00055", 1)
    item = aws[1].get_item(Key={"invoice_id": out["invoice_id"]})["Item"]
    assert (item["country"], item["currency"], item["total"]) == ("US", "USD", str(truth.total))


def test_same_file_twice_is_processed_once(aws, docs):
    """Duplicate S3 event or retry: Claude must not be paid twice."""
    truth = Invoice.model_validate_json(docs["us_json"].read_bytes())
    claude = FakeExtractor(truth)
    event = upload(aws[0], docs["us_pdf"], "inbox/us-0000.pdf")
    first = process(event, deps(aws, claude))
    second = process(event, deps(aws, claude))
    assert claude.calls == 1
    assert second == {"invoice_id": first["invoice_id"], "status": "extracted", "duplicate": True}


def test_pdf_with_its_xml_in_the_inbox_is_skipped(aws, docs):
    claude = FakeExtractor()
    upload(aws[0], docs["mx_xml"], "inbox/syn-0000.xml")
    out = process(upload(aws[0], docs["mx_pdf"], "inbox/syn-0000.pdf"), deps(aws, claude))
    assert (out["status"], out["reason"], claude.calls) == ("skipped", "xml_in_inbox", 0)


def test_extraction_failure_goes_to_review_with_its_cost(aws, docs):
    out = process(
        upload(aws[0], docs["us_pdf"], "inbox/us-0000.pdf"), deps(aws, FakeExtractor(fail=True))
    )
    assert (out["status"], out["reason"]) == ("needs_review", "extraction_failed")
    assert (out["cost_usd"], out["attempts"]) == ("0.001", 2)


def test_inconsistent_totals_go_to_review(aws, docs):
    truth = Invoice.model_validate_json(docs["us_json"].read_bytes())
    wrong = truth.model_copy(update={"total": truth.total + 100})
    out = process(
        upload(aws[0], docs["us_pdf"], "inbox/us-0000.pdf"), deps(aws, FakeExtractor(wrong))
    )
    assert out["status"] == "needs_review" and "TOTAL_MISMATCH" in out["issues"]


def test_invalid_xml_goes_to_review(aws, tmp_path):
    bad = tmp_path / "bad.xml"
    bad.write_text("<not-closed")
    out = process(upload(aws[0], bad, "inbox/bad.xml"), deps(aws, FakeExtractor()))
    assert (out["status"], out["reason"]) == ("needs_review", "invalid_xml")


def test_unsupported_file_is_skipped_without_a_record(aws, tmp_path):
    note = tmp_path / "note.txt"
    note.write_text("hello")
    out = process(upload(aws[0], note, "inbox/note.txt"), deps(aws, FakeExtractor()))
    assert out == {"status": "skipped", "reason": "unsupported_type"}
    assert aws[1].scan()["Count"] == 0


def test_failed_invoice_can_be_claimed_again(aws, docs):
    truth = Invoice.model_validate_json(docs["us_json"].read_bytes())
    event = upload(aws[0], docs["us_pdf"], "inbox/us-0000.pdf")
    iid = invoice_id(event["key"], event["etag"].strip('"'))
    aws[1].put_item(Item={"invoice_id": iid, "status": "failed"})  # set by the workflow's Catch
    claude = FakeExtractor(truth)
    assert process(event, deps(aws, claude))["status"] == "extracted" and claude.calls == 1


def test_url_encoded_key_from_the_event_is_resolved(aws, docs):
    event = upload(aws[0], docs["mx_xml"], "inbox/factura 1.xml")
    event["key"] = "inbox/factura+1.xml"  # how S3 events can encode a space
    assert process(event, deps(aws, FakeExtractor()))["status"] == "extracted"


def test_infrastructure_error_releases_the_claim_for_a_retry(aws, docs):
    class Broken(FakeExtractor):
        def extract(self, data: bytes) -> Extraction:
            raise ConnectionError("Bedrock unreachable")

    event = upload(aws[0], docs["us_pdf"], "inbox/us-0000.pdf")
    with pytest.raises(ProcessingError, match="^ConnectionError$"):
        process(event, deps(aws, Broken()))
    iid = invoice_id(event["key"], event["etag"].strip('"'))
    item = aws[1].get_item(Key={"invoice_id": iid})["Item"]
    assert (item["status"], item["reason"]) == ("failed", "ConnectionError")

    truth = Invoice.model_validate_json(docs["us_json"].read_bytes())
    assert process(event, deps(aws, FakeExtractor(truth)))["status"] == "extracted"


def test_provider_switch_builds_the_right_client(monkeypatch):
    from invoiceflow.handlers.extract import make_extractor

    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-test")  # config reads env before SSM
    api = make_extractor("anthropic")
    assert (api.provider, api.tier, api.fallback_tier) == ("anthropic", "haiku", "sonnet")
    assert type(api.client).__name__ == "Anthropic"
    assert type(make_extractor("bedrock").client).__name__ == "AnthropicBedrock"
    with pytest.raises(ValueError):
        make_extractor("openai")


def test_error_leaving_the_lambda_carries_no_invoice_values(aws, docs, caplog):
    """Step Functions keeps error messages for 90 days: only the type may leave."""

    class Leaky(FakeExtractor):
        def extract(self, data: bytes) -> Extraction:
            raise ValueError("bad value for issuer ABC010101AB1, contact ana@proveedor.mx")

    event = upload(aws[0], docs["us_pdf"], "inbox/us-0000.pdf")
    with pytest.raises(ProcessingError) as exc:
        process(event, deps(aws, Leaky()))
    assert str(exc.value) == "ValueError" and exc.value.__suppress_context__
    logged = caplog.text
    assert "ABC010101AB1" not in logged and "ana@proveedor.mx" not in logged
    assert "[RFC]" in logged and "[EMAIL]" in logged


def test_flagged_document_goes_to_review_even_if_numbers_add_up(aws, docs):
    truth = Invoice.model_validate_json(docs["us_json"].read_bytes())

    class Flagging(FakeExtractor):
        def extract(self, data: bytes) -> Extraction:
            return Extraction(truth, Decimal("0.0005"), "haiku", 1, [], instructions_detected=True)

    out = process(upload(aws[0], docs["us_pdf"], "inbox/us-0000.pdf"), deps(aws, Flagging()))
    assert out["status"] == "needs_review" and "INSTRUCTIONS_IN_DOCUMENT" in out["issues"]


def test_cfdi_with_an_unreadable_amount_goes_to_review(aws, docs, tmp_path):
    bad = tmp_path / "bad-values.xml"
    text = docs["mx_xml"].read_text(encoding="utf-8")
    start = text.index('SubTotal="') + len('SubTotal="')
    bad.write_text(text[:start] + "abc" + text[text.index('"', start) :], encoding="utf-8")
    out = process(upload(aws[0], bad, "inbox/bad-values.xml"), deps(aws, FakeExtractor()))
    assert (out["status"], out["reason"]) == ("needs_review", "invalid_xml")


def test_malformed_issuer_tax_id_goes_to_review(aws, docs):
    truth = Invoice.model_validate_json(docs["us_json"].read_bytes())
    bad = truth.model_copy(update={"issuer_tax_id": "BAD"})
    out = process(
        upload(aws[0], docs["us_pdf"], "inbox/us-0000.pdf"), deps(aws, FakeExtractor(bad))
    )
    assert out["status"] == "needs_review" and "TAX_ID_FORMAT" in out["issues"]


@pytest.mark.parametrize(
    "old,new,reason",
    [
        ('TipoDeComprobante="I"', 'TipoDeComprobante="E"', "unsupported_cfdi_type"),
        ('TipoDeComprobante="I"', "", "unsupported_cfdi_type"),
        (' UUID="', ' NoUUID="', "cfdi_not_stamped"),
        ("<cfdi:Comprobante ", "<!DOCTYPE x><cfdi:Comprobante ", "invalid_xml"),
        ("<cfdi:Comprobante ", '<!DOCTYPE x [<!ENTITY a "b">]><cfdi:Comprobante ', "invalid_xml"),
    ],
    ids=["credit_note", "type_missing", "no_uuid", "dtd", "dtd_with_entity"],
)
def test_cfdi_that_is_not_a_stamped_invoice_goes_to_review(aws, docs, tmp_path, old, new, reason):
    text = docs["mx_xml"].read_text(encoding="utf-8")
    assert old in text
    bad = tmp_path / "bad.xml"
    bad.write_text(text.replace(old, new, 1), encoding="utf-8")
    out = process(upload(aws[0], bad, "inbox/bad.xml"), deps(aws, FakeExtractor()))
    assert (out["status"], out["reason"]) == ("needs_review", reason)


@pytest.mark.parametrize("minutes,status", [(14, "processing"), (16, "extracted")])
def test_only_a_stale_extraction_claim_is_taken_over(aws, docs, minutes, status):
    """A Lambda that crashed or timed out leaves its claim as "processing"."""
    event = upload(aws[0], docs["mx_xml"], "inbox/syn-0000.xml")
    claimed = (datetime.now(UTC) - timedelta(minutes=minutes)).isoformat()
    iid = invoice_id(event["key"], event["etag"].strip('"'))
    aws[1].put_item(Item={"invoice_id": iid, "status": "processing", "claimed_at": claimed})
    assert process(event, deps(aws, FakeExtractor()))["status"] == status
