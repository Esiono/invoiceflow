"""Posting agent tests with a scripted fake Claude: no network, no cost, same result every run."""

import copy
from datetime import date
from decimal import Decimal
from types import SimpleNamespace as NS

import pytest

from invoiceflow.agent import proposal as P
from invoiceflow.agent.books import Bill, FakeBooks, Vendor, normalize_name
from invoiceflow.agent.posting import PostingAgent, run_tool
from invoiceflow.extraction.schema import Invoice, LineItem

UUID = "6F1A2B3C-4D5E-4F60-8A9B-0C1D2E3F4A5B"


def invoice(**overrides):
    data = dict(
        country="MX",
        uuid=UUID,
        issuer_tax_id="ACM010203AB1",
        issuer_name="ACME LOGISTICA, S.A. DE C.V.",
        receiver_tax_id="XEXX010101000",
        receiver_name="Border Imports LLC",
        issue_date=date(2026, 12, 1),
        currency="MXN",
        subtotal=Decimal("1000.00"),
        tax_total=Decimal("160.00"),
        total=Decimal("1160.00"),
        line_items=[
            LineItem(
                description="Flete Tijuana-Otay",
                quantity=Decimal("1"),
                unit_price=Decimal("1000.00"),
                amount=Decimal("1000.00"),
            )
        ],
    )
    data.update(overrides)
    return Invoice(**data)


def books(bills=()):
    return FakeBooks(
        vendors=[
            Vendor("V1", "Acme Logistica", "ACM010203AB1", "MX"),
            Vendor("V2", "Office Depot", "12-3456789", "US"),
        ],
        bills=list(bills),
    )


def tool_use(name, args, id_):
    return NS(type="tool_use", id=id_, name=name, input=args)


def reply(*blocks):
    return NS(
        content=list(blocks),
        stop_reason="tool_use",
        model="claude-haiku-5-5",
        usage=NS(input_tokens=1000, output_tokens=100, cache_creation=None),
        _request_id="req",
    )


class ScriptedClient:
    """Returns the scripted replies in order and records every request."""

    def __init__(self, replies):
        self.replies = list(replies)
        self.calls = []
        self.messages = self

    def create(self, **kwargs):
        self.calls.append(copy.deepcopy(kwargs))  # the request as sent; the list grows later
        return self.replies.pop(0)


def propose(vendor_id="V1", account_id="62", amount="1000.00", decision="propose"):
    lines = [{"description": "Flete Tijuana-Otay", "amount": amount, "account_id": account_id}]
    args = {"decision": decision, "vendor_id": vendor_id, "lines": lines, "reason": "test"}
    return reply(tool_use("propose_bill", args, "t9"))


def happy_script(final=None):
    return [
        reply(tool_use("search_vendors", {"query": "ACM010203AB1"}, "t1")),
        reply(tool_use("recent_bills", {"vendor_id": "V1"}, "t2")),
        reply(tool_use("list_expense_accounts", {}, "t3")),
        final or propose(),
    ]


def run(script, bills=(), **inv):
    client = ScriptedClient(script)
    agent = PostingAgent(client=client, provider="anthropic", books=books(bills))
    return agent.propose(invoice(**inv)), client


def test_happy_path_proposes_bill_with_tax_line_added_by_code():
    result, client = run(happy_script())
    assert result.status == "proposed", result.issues
    assert result.vendor_name == "Acme Logistica"
    assert [line.account_name for line in result.lines] == ["Freight & Shipping", "IVA Acreditable"]
    assert result.total == Decimal("1160.00")
    assert result.turns == 4
    assert result.tool_calls == [
        "search_vendors",
        "recent_bills",
        "list_expense_accounts",
        "propose_bill",
    ]
    assert result.cost_usd > 0 and len(client.calls) == 4


def test_tool_results_go_back_with_matching_ids_and_every_reply_must_be_a_tool():
    _, client = run(happy_script())
    second = client.calls[1]
    assert second["tool_choice"] == {"type": "any"}
    result_block = second["messages"][-1]["content"][0]
    assert result_block["tool_use_id"] == "t1"
    assert "V1" in result_block["content"]


def test_invented_vendor_is_caught():
    result, _ = run(happy_script(propose(vendor_id="V999")))
    assert result.status == "needs_review"
    assert P.VENDOR_NOT_FOUND in result.issues


def test_vendor_with_other_tax_id_is_caught():
    result, _ = run(happy_script(propose(vendor_id="V2")))
    assert P.VENDOR_TAX_ID_MISMATCH in result.issues


def test_tax_or_unknown_account_on_a_line_is_caught():
    result, _ = run(happy_script(propose(account_id="20")))  # IVA asset, not an expense
    assert P.ACCOUNT_NOT_EXPENSE in result.issues


def test_lines_that_dont_add_up_are_caught():
    result, _ = run(happy_script(propose(amount="900.00")))
    assert P.LINES_DONT_MATCH_SUBTOTAL in result.issues
    assert P.TOTAL_MISMATCH in result.issues


def test_duplicate_by_cfdi_uuid_is_caught_even_if_agent_proposes():
    old = Bill("B1", "V1", date(2026, 11, 1), Decimal("50.00"), "MXN", "62", ref=UUID)
    result, _ = run(happy_script(), bills=[old])
    assert P.POSSIBLE_DUPLICATE in result.issues
    assert result.status == "needs_review"


def test_duplicate_by_same_date_and_total_is_caught():
    old = Bill("B1", "V1", date(2026, 12, 1), Decimal("1160.00"), "MXN", "62")
    result, _ = run(happy_script(), bills=[old], uuid=None)
    assert P.POSSIBLE_DUPLICATE in result.issues


def test_agent_can_ask_for_review():
    result, _ = run(happy_script(propose(vendor_id="", decision="needs_review")))
    assert P.AGENT_ASKED_REVIEW in result.issues


def test_agent_that_never_proposes_stops_at_turn_limit_and_cost_is_counted():
    script = [reply(tool_use("list_expense_accounts", {}, f"t{i}")) for i in range(6)]
    result, client = run(script)
    assert result.issues == [P.AGENT_DID_NOT_FINISH]
    assert len(client.calls) == 6
    assert result.cost_usd == Decimal("0.00090")  # 6 x (1000 in x $0.10 + 100 out x $0.50)/MTok


def test_us_invoice_tax_goes_to_sales_tax_paid():
    us = dict(
        country="US",
        uuid=None,
        issuer_tax_id="12-3456789",
        currency="USD",
        line_items=[],
    )
    final = propose(vendor_id="V2", account_id="60")
    result, _ = run(happy_script(final), **us)
    assert result.status == "proposed", result.issues
    assert result.lines[-1].account_name == "Sales Tax Paid"


def test_unknown_tool_returns_error_to_the_model():
    text, is_error = run_tool(books(), "create_vendor", {})
    assert is_error and "unknown tool" in text


def test_vendor_search_matches_tax_id_and_name_variants():
    b = books()
    assert [v.id for v in b.search_vendors("acm010203ab1")] == ["V1"]
    assert [v.id for v in b.search_vendors("ACME LOGISTICA, S.A. DE C.V.")] == ["V1"]
    assert b.search_vendors("Nobody Inc") == []
    assert normalize_name("Acme, S.A. de C.V.") == "acme"


def test_proposal_to_dict_has_plain_types():
    result, _ = run(happy_script())
    data = result.to_dict()
    assert data["total"] == "1160.00"
    assert data["lines"][0]["amount"] == "1000.00"


def test_vendor_without_usable_tax_id_goes_to_review():
    client = ScriptedClient(happy_script(propose(vendor_id="V3")))
    b = books()
    b.vendors.append(Vendor("V3", "Acme Logistica Norte", "", "MX"))
    result = PostingAgent(client=client, provider="anthropic", books=b).propose(invoice())
    assert P.VENDOR_TAX_ID_UNVERIFIED in result.issues
    assert result.status == "needs_review"


def text_reply(text):
    return NS(
        content=[NS(type="text", text=text)],
        stop_reason="end_turn",
        model="claude-sonnet-5-5",
        usage=NS(input_tokens=1000, output_tokens=100, cache_creation=None),
        _request_id="req",
    )


def test_sonnet_uses_auto_and_a_text_reply_gets_a_reminder():
    script = [text_reply("I think the vendor is Acme."), *happy_script()]
    client = ScriptedClient(script)
    agent = PostingAgent(client=client, provider="anthropic", books=books(), tier="sonnet")
    result = agent.propose(invoice())
    assert client.calls[0]["tool_choice"] == {"type": "auto"}
    assert (
        client.calls[1]["messages"][-1]["content"]
        == "Use the tools. Finish by calling propose_bill."
    )
    assert result.status == "proposed" and result.turns == 5


def test_haiku_is_forced_to_call_a_tool():
    _, client = run(happy_script())
    assert all(c["tool_choice"] == {"type": "any"} for c in client.calls)


def test_default_prompt_tells_the_agent_a_missing_tax_id_is_normal():
    _, client = run(happy_script())
    system = client.calls[0]["system"]
    assert "no tax ID for a vendor; that is normal" in system
    assert "never use a catch-all account" in system


def test_proposal_records_which_prompt_produced_it():
    result, _ = run(happy_script())
    assert result.prompt == "v2" and result.to_dict()["prompt"] == "v2"


def test_a_vendor_named_only_by_legal_suffixes_matches_nothing():
    from invoiceflow.agent.books import match_vendors

    vendors = [Vendor("V1", "S.A. de C.V.", "", "MX"), Vendor("V2", "Acme Logistica", "", "MX")]
    assert normalize_name("S.A. de C.V.") == ""
    assert [v.id for v in match_vendors(vendors, "Acme")] == ["V2"]
    assert [v.id for v in FakeBooks(vendors=vendors).search_vendors("Acme")] == ["V2"]


# ---- the proposed lines and the invoice ----------------------------------------------------


def check(amounts, proposed, bills=(), **over):
    """Invoice lines `amounts`, proposed as `proposed`: the checked result."""
    items = [
        LineItem(description=f"item {n}", quantity=Decimal(1), unit_price=a, amount=a)
        for n, a in enumerate(map(Decimal, amounts))
    ]
    total = sum(map(Decimal, amounts))
    data = dict(line_items=items, subtotal=total, tax_total=Decimal(0), total=total)
    data.update(over)
    answer = {
        "decision": "propose",
        "vendor_id": "V1",
        "lines": [
            {"description": f"item {n}", "amount": a, "account_id": "62"}
            for n, a in enumerate(proposed)
        ],
    }
    return P.build_proposal(answer, invoice(**data), books(bills))


def test_the_invoice_amounts_line_by_line_are_accepted():
    assert check(["90.00", "10.00"], ["90", "10"]).status == "proposed"


@pytest.mark.parametrize(
    "proposed",
    [["10.00", "90.00"], ["1000100.00", "-1000000.00"], ["90.01", "9.99"], ["100.00"]],
    ids=["swapped", "offsetting_pair", "off_by_a_cent", "merged"],
)
def test_amounts_that_only_add_up_go_to_review(proposed):
    result = check(["90.00", "10.00"], proposed)
    assert result.status == "needs_review"
    assert result.issues == ["LINES_DONT_MATCH_INVOICE"]


def test_an_invoice_without_line_items_is_checked_by_its_sum():
    assert check(["100.00"], ["60", "40"], line_items=[]).status == "proposed"


@pytest.mark.parametrize(
    "over,code",
    [
        ({"country": "CA"}, "UNSUPPORTED_COUNTRY"),
        ({"currency": ""}, "UNSUPPORTED_CURRENCY"),
        ({"currency": "GBP"}, "UNSUPPORTED_CURRENCY"),
    ],
    ids=["country_ca", "blank_currency", "unknown_currency"],
)
def test_unsupported_country_or_currency_goes_to_review(over, code):
    result = check(["100.00"], ["100.00"], **over)
    assert result.status == "needs_review" and result.issues == [code]


def test_duplicate_older_than_the_lookback_is_found_by_its_date():
    old = Bill("B0", "V1", date(2026, 12, 1), Decimal("100.00"), "MXN", "62")
    newer = [
        Bill(f"N{n}", "V1", date(2027, 1, 1), Decimal("5"), "MXN", "62")
        for n in range(P.DUPLICATE_LOOKBACK)
    ]
    result = check(["100.00"], ["100.00"], bills=[old, *newer])
    assert P.POSSIBLE_DUPLICATE in result.issues


@pytest.mark.parametrize(
    "over,code",
    [
        ({"subtotal": Decimal("100.02"), "line_items": []}, P.LINES_DONT_MATCH_SUBTOTAL),
        ({"total": Decimal("100.02")}, P.TOTAL_MISMATCH),
    ],
    ids=["subtotal", "total"],
)
def test_money_checks_tolerate_one_cent_and_no_more(over, code):
    assert code in check(["100.00"], ["100.00"], **over).issues
    one_cent = {k: Decimal("100.01") if k != "line_items" else v for k, v in over.items()}
    assert check(["100.00"], ["100.00"], **one_cent).status == "proposed"


def test_the_bill_line_carries_the_invoice_description_not_the_model_wording():
    inv = invoice()
    lines = [
        {"description": "Office chairs", "amount": str(i.amount), "account_id": "62"}
        for i in inv.line_items
    ]
    answer = {"decision": "propose", "vendor_id": "V1", "lines": lines}
    result = P.build_proposal(answer, inv, books())
    assert result.status == "proposed", result.issues
    assert result.lines[0].description == inv.line_items[0].description


def test_a_long_invoice_description_is_capped():
    item = LineItem(description="x" * 300, quantity=1, unit_price=1000, amount=1000)
    inv = invoice(line_items=[item])
    answer = {
        "decision": "propose",
        "vendor_id": "V1",
        "lines": [{"description": "y", "amount": "1000.00", "account_id": "62"}],
    }
    assert P.build_proposal(answer, inv, books()).lines[0].description == "x" * 200


@pytest.mark.parametrize("answer", ["100.00", "99.999999"])
def test_six_decimal_amounts_are_compared_and_written_in_cents(answer):
    result = check(["99.999999"], [answer], subtotal=Decimal("100.00"), total=Decimal("100.00"))
    assert result.status == "proposed", result.issues
    assert result.lines[0].amount == Decimal("100.00")


def test_rounding_drift_over_many_lines_goes_to_the_largest_line():
    amounts = ["33.333333"] * 10
    total = Decimal("333.33")
    result = check(amounts, amounts, subtotal=total, total=total)
    assert result.status == "proposed", result.issues
    assert result.total == total
    assert sorted(line.amount for line in result.lines)[-1] == Decimal("33.36")


def test_two_decimal_lines_are_never_adjusted():
    total = Decimal("20.01")
    result = check(["10.00", "10.00"], ["10.00", "10.00"], subtotal=total, total=total)
    assert [line.amount for line in result.lines] == [Decimal("10.00")] * 2


def test_the_tax_line_is_rounded_to_cents():
    result = check(
        ["100.00"],
        ["100.00"],
        tax_total=Decimal("16.004999"),
        total=Decimal("116.004999"),
    )
    assert result.status == "proposed", result.issues
    assert str(result.lines[-1].amount) == "16.00"


def test_duplicate_one_cent_away_is_caught():
    old = Bill("B0", "V1", date(2026, 12, 1), Decimal("100.01"), "MXN", "62")
    result = check(["100.00"], ["100.00"], bills=[old], uuid=None)
    assert P.POSSIBLE_DUPLICATE in result.issues
