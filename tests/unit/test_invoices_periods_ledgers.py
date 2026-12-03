from datetime import date
from decimal import Decimal
import pytest

from core.models import InvoiceSequence, Purchase
from core.services.dashboard import period_choices, period_range
from core.services.invoice_number import (
    next_number,
    next_purchase_ref,
    next_sale_invoice_no,
    next_supplier_bill_no,
    peek_supplier_bill_no,
)
from core.services.periods import date_range, parse_date, period_chips


@pytest.mark.django_db
def test_sale_invoice_numbers_follow_company_prefix_and_increment(rice_stock):
    day = date(2026, 11, 5)

    first = next_sale_invoice_no(rice_stock.company, day)
    second = next_sale_invoice_no(rice_stock.company, day)

    assert first == "RICE-20261105-0001"
    assert second == "RICE-20261105-0002"


@pytest.mark.django_db
def test_number_sequences_are_separate_by_date_and_prefix(rice_stock):
    day = date(2026, 11, 5)

    first = next_number(rice_stock.company, "doc", day)
    other_day = next_number(rice_stock.company, "DOC", date(2026, 11, 6))
    other_prefix = next_number(rice_stock.company, "INV", day)

    assert first == "DOC-20261105-0001"
    assert other_day == "DOC-20261106-0001"
    assert other_prefix == "INV-20261105-0001"


@pytest.mark.django_db
def test_number_sequences_are_isolated_between_companies(rice_stock):
    from core.models import Company

    other = Company.objects.create(
        company_name="Other Rice Traders",
        owner_name="Other Owner",
        mobile="9876543220",
        invoice_prefix="RICE",
        subscription_start=date(2026, 1, 1),
        subscription_end=date(2027, 1, 1),
    )
    day = date(2026, 11, 5)

    first_company = next_sale_invoice_no(rice_stock.company, day)
    second_company = next_sale_invoice_no(other, day)

    assert first_company == second_company == "RICE-20261105-0001"


@pytest.mark.django_db
def test_purchase_reference_uses_independent_series(rice_stock):
    day = date(2026, 11, 5)

    sale_no = next_sale_invoice_no(rice_stock.company, day)
    purchase_ref = next_purchase_ref(rice_stock.company, day)

    assert sale_no.startswith("RICE-")
    assert purchase_ref == "PUR-20261105-0001"


@pytest.mark.django_db
def test_supplier_bill_number_skips_existing_manual_number(rice_stock):
    Purchase.objects.create(
        company=rice_stock.company,
        mill=rice_stock.mill,
        invoice_no="BILL-001",
        purchase_date=date(2026, 11, 5),
        total_amount=Decimal("100"),
    )

    assert next_supplier_bill_no(rice_stock.mill) == "BILL-002"


@pytest.mark.django_db
def test_peek_supplier_bill_number_does_not_reserve_sequence(rice_stock):
    key = f"BILL-M{rice_stock.mill.pk}"

    assert peek_supplier_bill_no(rice_stock.mill) == "BILL-001"
    assert InvoiceSequence.objects.filter(company=rice_stock.company, key=key).exists() is False
    assert next_supplier_bill_no(rice_stock.mill) == "BILL-001"


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("2026-02-28", date(2026, 2, 28)),
        ("", None),
        ("2026-02-30", None),
        ("not-a-date", None),
    ],
)
def test_parse_date_handles_valid_empty_and_malformed_values(raw, expected):
    assert parse_date(raw) == expected


@pytest.mark.parametrize(
    ("params", "expected"),
    [
        ({"from": "2026-05-10", "to": "2026-05-01"}, (date(2026, 5, 1), date(2026, 5, 10))),
        ({"from": "2026-05-10"}, (date(2026, 5, 10), None)),
        ({"from": "bad", "to": "2026-05-10"}, (None, date(2026, 5, 10))),
    ],
)
def test_date_range_orders_or_preserves_partial_filters(params, expected):
    assert date_range(params) == expected


def test_period_chips_marks_selected_range_and_all_time():
    today = date(2026, 5, 17)

    chips = period_chips(today, date(2026, 5, 1), today)

    assert len(chips) == 6
    assert [chip["label"] for chip in chips if chip["active"]] == ["This month"]
    assert chips[-1]["from"] is None
    assert chips[-1]["to"] is None


@pytest.mark.parametrize(
    ("period", "today", "key", "start", "end"),
    [
        ("today", date(2026, 5, 17), "today", date(2026, 5, 17), date(2026, 5, 17)),
        ("month", date(2026, 2, 10), "month", date(2026, 2, 1), date(2026, 2, 28)),
        ("last_month", date(2026, 1, 10), "last_month", date(2025, 12, 1), date(2025, 12, 31)),
        ("fy", date(2026, 2, 10), "fy", date(2025, 4, 1), date(2026, 3, 31)),
        ("unknown", date(2026, 5, 17), "month", date(2026, 5, 1), date(2026, 5, 31)),
    ],
)
def test_dashboard_period_range_handles_calendar_and_financial_years(
    period, today, key, start, end
):
    result = period_range(period, today)

    assert (result["key"], result["start"], result["end"]) == (key, start, end)


def test_dashboard_period_choices_are_available():
    assert [choice["key"] for choice in period_choices()] == [
        "today", "month", "last_month", "fy"
    ]
