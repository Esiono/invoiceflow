"""QuickBooks reader tests with a fake HTTP function and a fake SSM: no network, no Intuit."""

import urllib.parse
from datetime import date
from decimal import Decimal

import pytest

from invoiceflow.agent.books import tax_id_match
from invoiceflow.agent.qbo import QboAuth, QboError, QuickBooksBooks


class FakeSSM:
    def __init__(self):
        self.values = {
            "/invoiceflow/dev/qbo/client-id": "id",
            "/invoiceflow/dev/qbo/client-secret": "secret",
            "/invoiceflow/dev/qbo/refresh-token": "old-refresh",
        }
        self.puts = []

    def get_parameter(self, Name, WithDecryption):
        return {"Parameter": {"Value": self.values[Name]}}

    def put_parameter(self, Name, Value, Type, Overwrite):
        self.puts.append((Name, Type))
        self.values[Name] = Value


VENDORS = [
    {"Id": "56", "DisplayName": "Acme Logistica", "TaxIdentifier": "XXXXXXXXX3AB1"},
    {"Id": "57", "DisplayName": "Bob's Burger Joint"},
]
ACCOUNTS = [
    {"Id": "7", "Name": "Freight & Shipping", "AccountType": "Expense"},
    {"Id": "8", "Name": "Sales Tax Paid", "AccountType": "Expense"},
    {"Id": "9", "Name": "IVA Acreditable", "AccountType": "Other Current Asset"},
    {"Id": "10", "Name": "Checking", "AccountType": "Bank"},
]
BILL = {
    "Id": "145",
    "VendorRef": {"value": "56"},
    "TxnDate": "2026-11-03",
    "TotalAmt": 1160.0,
    "CurrencyRef": {"value": "USD"},
    "PrivateNote": "CFDI 6f1a2b3c-4d5e-4f60-8a9b-0c1d2e3f4a5b",
    "Line": [
        {
            "DetailType": "AccountBasedExpenseLineDetail",
            "AccountBasedExpenseLineDetail": {"AccountRef": {"value": "7"}},
        }
    ],
}


class FakeHttp:
    def __init__(self, new_refresh="new-refresh"):
        self.calls = []
        self.new_refresh = new_refresh

    def __call__(self, method, url, headers, body):
        self.calls.append((method, url))
        if "oauth2" in url:
            return {"access_token": "at", "refresh_token": self.new_refresh, "expires_in": 3600}
        if "from+Vendor" in url:
            return {"QueryResponse": {"Vendor": VENDORS}}
        if "from+Account" in url:
            return {"QueryResponse": {"Account": ACCOUNTS}}
        if "from+Bill" in url:
            return {"QueryResponse": {"Bill": [BILL]}}
        raise AssertionError(url)


def make(http=None, ssm=None):
    http = http or FakeHttp()
    ssm = ssm or FakeSSM()
    return QuickBooksBooks(auth=QboAuth(ssm=ssm, http=http), realm_id="123", http=http), http, ssm


def test_rotated_refresh_token_is_saved_to_ssm_and_access_token_reused():
    books, http, ssm = make()
    books.search_vendors("acme")
    books.recent_bills("56")
    assert ssm.values["/invoiceflow/dev/qbo/refresh-token"] == "new-refresh"
    assert ssm.puts == [("/invoiceflow/dev/qbo/refresh-token", "SecureString")]
    assert sum("oauth2" in url for _, url in http.calls) == 1  # one refresh per hour, not per call


def test_unchanged_refresh_token_is_not_rewritten():
    books, _, ssm = make(http=FakeHttp(new_refresh="old-refresh"))
    books.expense_accounts()
    assert ssm.puts == []


def test_vendor_search_matches_masked_tax_id_tail_and_name():
    books, _, _ = make()
    assert [v.id for v in books.search_vendors("ACM010203AB1")] == ["56"]
    assert [v.id for v in books.search_vendors("Bob's Burger Joint")] == ["57"]


def test_expense_accounts_exclude_tax_and_non_expense_accounts():
    books, _, _ = make()
    assert [a.name for a in books.expense_accounts()] == ["Freight & Shipping"]
    assert books.tax_account("MX").name == "IVA Acreditable"
    assert books.tax_account("US").name == "Sales Tax Paid"
    assert books.get_account("10").type == "Bank"  # known, so the check can say "not expense"


def test_recent_bills_map_account_and_cfdi_uuid_from_private_note():
    books, http, _ = make()
    (bill,) = books.recent_bills("56")
    assert bill.txn_date == date(2026, 11, 3)
    assert bill.total == Decimal("1160.0")
    assert bill.account_id == "7"
    assert bill.ref == "6F1A2B3C-4D5E-4F60-8A9B-0C1D2E3F4A5B"
    assert "VendorRef+%3D+%2756%27" in http.calls[-1][1]


@pytest.mark.parametrize("bad", ["56' or '1'='1", "abc", "", "56;"])
def test_model_text_never_reaches_a_query(bad):
    books, http, _ = make()
    assert books.recent_bills(bad) == []
    assert http.calls == []  # not even a token refresh


def test_missing_tax_account_says_how_to_fix():
    books, _, _ = make()
    books._load_accounts()
    books._all_accounts.pop("9")
    with pytest.raises(QboError, match="qbo_setup_accounts"):
        books.tax_account("MX")


@pytest.mark.parametrize(
    "stored,given,expected",
    [
        ("ACM010203AB1", "acm010203ab1", True),
        ("12-3456789", "123456789", True),
        ("XXXXX6789", "12-3456789", True),
        ("XXXXX6789", "12-3450000", False),
        ("XXXXXXX89", "12-3456789", None),  # too little visible to compare
        ("", "12-3456789", None),
        ("XAXX010101000", "XAXX010101000", True),  # generic RFC starts with X but isn't masked
    ],
)
def test_tax_id_match(stored, given, expected):
    assert tax_id_match(stored, given) is expected


def test_refresh_reloads_vendors_and_accounts():
    """A warm Lambda keeps the object; each propose or execute must see the books as they are."""
    books, http, _ = make()

    def count(entity):
        return sum(f"from+{entity}" in url for _, url in http.calls)

    books.search_vendors("acme")
    books.expense_accounts()
    books.search_vendors("acme")  # within one invocation: loaded once
    assert (count("Vendor"), count("Account")) == (1, 1)
    books.refresh()
    books.search_vendors("acme")
    books.expense_accounts()
    assert (count("Vendor"), count("Account")) == (2, 2)


def test_bills_on_queries_the_vendor_and_date():
    books, http, _ = make()
    (bill,) = books.bills_on("56", date(2026, 11, 3))
    query = urllib.parse.unquote_plus(http.calls[-1][1])
    assert "VendorRef = '56' and TxnDate = '2026-11-03'" in query
    assert bill.id == "145"


@pytest.mark.parametrize("bad", ["56' or '1'='1", "abc", "", "56;"])
def test_model_text_never_reaches_a_date_query(bad):
    books, http, _ = make()
    assert books.bills_on(bad, date(2026, 11, 3)) == []
    assert http.calls == []
