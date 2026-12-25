"""Claude extractor tests with a fake client: no network, no cost."""

import base64
import json
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace as NS

import pytest

from invoiceflow.extraction.claude_extract import (
    INVOICE_JSON_SCHEMA,
    SYSTEM_PROMPT,
    ClaudeExtractor,
    to_invoice,
)
from invoiceflow.extraction.result import ExtractionFailed

GOOD = {
    "country": "mx",
    "uuid": "6f1c2a7e-1b2c-4d3e-8f90-0a1b2c3d4e5f",
    "issuer_tax_id": "ABC010101AB1",
    "issuer_name": "PAPELERIA DEL NORTE",
    "receiver_tax_id": "XAXX010101000",
    "receiver_name": "PUBLICO EN GENERAL",
    "issue_date": "2026-11-03",
    "currency": "mxn",
    "subtotal": "1000.00",
    "tax_total": "80.00",
    "total": "1080.00",
    "line_items": [
        {"description": "Papel", "quantity": "2", "unit_price": "500.00", "amount": "1000.00"}
    ],
}
BAD_TOTAL = {**GOOD, "total": "1999.00"}


def reply(text: str, stop_reason: str = "end_turn"):
    return NS(
        content=[NS(type="text", text=text)],
        stop_reason=stop_reason,
        usage=NS(
            input_tokens=2000, output_tokens=300, cache_read_input_tokens=0, cache_creation=None
        ),
        _request_id="req_x",
    )


class FakeMessages:
    def __init__(self, replies):
        self.replies = list(replies)
        self.calls = []

    def create(self, **kwargs):
        self.calls.append(kwargs)
        r = self.replies.pop(0)
        r.model = kwargs["model"]
        return r


class FakeClient:
    def __init__(self, *replies):
        self.messages = FakeMessages(replies)


@pytest.fixture
def pdf(tmp_path: Path) -> Path:
    p = tmp_path / "inv.pdf"
    p.write_bytes(b"%PDF-1.4 fake")
    return p


def test_to_invoice_normalizes_uuid_currency_and_empty_uuid():
    inv = to_invoice(GOOD)
    assert inv.uuid == "6F1C2A7E-1B2C-4D3E-8F90-0A1B2C3D4E5F"
    assert inv.currency == "MXN"
    assert to_invoice({**GOOD, "uuid": ""}).uuid is None


def test_success_on_first_attempt_sends_pdf_schema_and_system_prompt(pdf: Path):
    client = FakeClient(reply(json.dumps(GOOD)))
    out = ClaudeExtractor(client, "anthropic", "haiku", fallback_tier="sonnet")(pdf)

    assert out.attempts == 1 and out.model == "claude-haiku-5-5"
    assert out.invoice.total == Decimal("1080.00")
    # 2000 in x 0.10 + 300 out x 0.50, per million tokens
    assert out.cost_usd == Decimal("0.00035")

    sent = client.messages.calls[0]
    assert sent["system"] == SYSTEM_PROMPT
    assert sent["output_config"] == {
        "format": {"type": "json_schema", "schema": INVOICE_JSON_SCHEMA}
    }
    doc = sent["messages"][0]["content"][0]
    assert doc["type"] == "document" and doc["source"]["media_type"] == "application/pdf"
    assert base64.b64decode(doc["source"]["data"]) == pdf.read_bytes()


def test_unparseable_reply_falls_back_and_both_costs_count(pdf: Path):
    client = FakeClient(reply("not json"), reply(json.dumps(GOOD)))
    out = ClaudeExtractor(client, "anthropic", "haiku", fallback_tier="sonnet")(pdf)
    assert out.attempts == 2 and out.model == "claude-sonnet-5-5"
    # haiku 0.00035 + sonnet (2000 x 2 + 300 x 10) / 1e6 = 0.007
    assert out.cost_usd == Decimal("0.00735")


def test_truncated_reply_falls_back(pdf: Path):
    client = FakeClient(reply('{"uuid": "', stop_reason="max_tokens"), reply(json.dumps(GOOD)))
    out = ClaudeExtractor(client, "anthropic", "haiku", fallback_tier="sonnet")(pdf)
    assert out.attempts == 2


def test_critical_rule_failure_falls_back(pdf: Path):
    client = FakeClient(reply(json.dumps(BAD_TOTAL)), reply(json.dumps(GOOD)))
    out = ClaudeExtractor(client, "anthropic", "haiku", fallback_tier="sonnet")(pdf)
    assert out.attempts == 2 and out.issues == []


def test_both_inconsistent_returns_last_answer_with_issues_for_review(pdf: Path):
    client = FakeClient(reply(json.dumps(BAD_TOTAL)), reply(json.dumps(BAD_TOTAL)))
    out = ClaudeExtractor(client, "anthropic", "haiku", fallback_tier="sonnet")(pdf)
    assert out.attempts == 2
    assert "TOTAL_MISMATCH" in out.issues


def test_all_attempts_unparseable_raises_with_cost(pdf: Path):
    client = FakeClient(reply("nope"), reply("still nope"))
    with pytest.raises(ExtractionFailed) as exc:
        ClaudeExtractor(client, "anthropic", "haiku", fallback_tier="sonnet")(pdf)
    assert exc.value.cost_usd == Decimal("0.00735")
    assert exc.value.attempts == 2


def test_failure_without_fallback_reports_one_attempt(pdf: Path):
    """Regression: the runner counted a failed single-model run as 'fallback used'."""
    with pytest.raises(ExtractionFailed) as exc:
        ClaudeExtractor(FakeClient(reply("nope")), "anthropic", "haiku")(pdf)
    assert exc.value.attempts == 1


def test_no_fallback_configured_means_single_attempt(pdf: Path):
    client = FakeClient(reply("nope"))
    with pytest.raises(ExtractionFailed):
        ClaudeExtractor(client, "anthropic", "haiku")(pdf)
    assert len(client.messages.calls) == 1


def test_effort_is_sent_only_when_set(pdf: Path):
    client = FakeClient(reply(json.dumps(GOOD)))
    ClaudeExtractor(client, "anthropic", "haiku", effort="low")(pdf)
    assert client.messages.calls[0]["output_config"]["effort"] == "low"


def test_prompt_and_schema_cover_both_countries():
    assert "country" in INVOICE_JSON_SCHEMA["required"]
    for phrase in ("DD/MM/YYYY", "MM/DD/YYYY", "EIN", "sales tax", "MXN on a Mexican invoice"):
        assert phrase in SYSTEM_PROMPT


def test_to_invoice_upper_cases_country():
    assert to_invoice(GOOD).country == "MX"


def test_parse_error_names_the_field_not_the_value():
    from pydantic import ValidationError

    from invoiceflow.extraction.claude_extract import _parse_error

    try:
        to_invoice({**GOOD, "issue_date": "2026-13-45"})
    except ValidationError as exc:
        message = _parse_error(exc)
    assert message.startswith("PARSE_ERROR: issue_date")
    assert "2026-13-45" not in message  # values can hold personal data; keep them out of logs


def test_default_is_haiku_with_sonnet_fallback():
    from invoiceflow.extraction.claude_extract import DEFAULT_FALLBACK_TIER, DEFAULT_TIER

    assert (DEFAULT_TIER, DEFAULT_FALLBACK_TIER) == ("haiku", "sonnet")


def test_instructions_flag_is_kept_off_the_invoice_and_reported(pdf: Path):
    reply_json = json.dumps({**GOOD, "contains_instructions": True})
    result = ClaudeExtractor(FakeClient(reply(reply_json)), "anthropic", "haiku", "sonnet")(pdf)
    assert result.instructions_detected
    assert "INSTRUCTIONS_IN_DOCUMENT" in result.issues
    assert result.attempts == 1  # a flag sends the invoice to a human, it doesn't trigger Sonnet


def test_clean_document_is_not_flagged(pdf: Path):
    reply_json = json.dumps({**GOOD, "contains_instructions": False})
    result = ClaudeExtractor(FakeClient(reply(reply_json)), "anthropic", "haiku")(pdf)
    assert not result.instructions_detected and "INSTRUCTIONS_IN_DOCUMENT" not in result.issues


def test_schema_requires_the_flag():
    assert "contains_instructions" in INVOICE_JSON_SCHEMA["required"]
    assert INVOICE_JSON_SCHEMA["properties"]["contains_instructions"]["type"] == "boolean"


def test_instructions_flag_survives_a_reply_that_fails_validation(pdf: Path):
    bad = {**GOOD, "issue_date": "", "contains_instructions": True}
    ok = {**GOOD, "contains_instructions": False}
    client = FakeClient(reply(json.dumps(bad)), reply(json.dumps(ok)))
    out = ClaudeExtractor(client, "anthropic", "haiku", fallback_tier="sonnet")(pdf)
    assert out.instructions_detected and "INSTRUCTIONS_IN_DOCUMENT" in out.issues


@pytest.mark.parametrize("text", ["[]", "null", '"text"', "7"])
def test_a_reply_that_is_not_an_object_is_a_parse_error(pdf: Path, text: str):
    with pytest.raises(ExtractionFailed) as exc:
        ClaudeExtractor(FakeClient(reply(text)), "anthropic", "haiku")(pdf)
    assert "PARSE_ERROR" in str(exc.value)
