from decimal import Decimal

import pytest
from django.test import override_settings
from billing.services import razorpay_enabled
from core.models import Sale, SaleItem
from core.services.sale_service import (
    broker_commission,
    compute_totals,
    earned_profit,
    payment_status,
)


def sale_item(*, rate, gst):
    return SaleItem(
        bag_count=1,
        bag_weight=Decimal("1"),
        rate_per_kg=Decimal(rate),
        gst_percent=Decimal(gst),
    )


def test_interstate_sale_reports_full_gst_as_igst():
    totals = compute_totals([sale_item(rate="100", gst="5")], Sale.IGST)

    assert totals["taxable_amount"] == Decimal("100.00")
    assert totals["igst_amount"] == Decimal("5.00")
    assert totals["cgst_amount"] == Decimal("0.00")
    assert totals["sgst_amount"] == Decimal("0.00")


def test_same_state_sale_assigns_odd_paisa_to_cgst_without_loss():
    totals = compute_totals([sale_item(rate="10.10", gst="10")], Sale.CGST_SGST)

    assert totals["gst_amount"] == Decimal("1.01")
    assert totals["cgst_amount"] == Decimal("0.51")
    assert totals["sgst_amount"] == Decimal("0.50")
    assert totals["cgst_amount"] + totals["sgst_amount"] == totals["gst_amount"]


def test_no_tax_clears_item_rate_and_gst_amount():
    item = sale_item(rate="100", gst="5")

    totals = compute_totals([item], Sale.NO_TAX)

    assert item.gst_percent == Decimal("0")
    assert totals["gst_amount"] == Decimal("0.00")
    assert totals["total_amount"] == Decimal("100.00")


@pytest.mark.parametrize(
    ("commission_type", "rate", "bags", "kg", "taxable", "expected"),
    [
        ("per_bag", "2.50", 8, 400, 16000, "20.00"),
        ("per_kg", "0.10", 8, 400, 16000, "40.00"),
        ("per_quintal", "10", 8, 400, 16000, "40.00"),
        ("percent", "1.25", 8, 400, 16000, "200.00"),
        ("unknown", "5", 8, 400, 16000, "0.00"),
        ("per_bag", "0", 8, 400, 16000, "0.00"),
    ],
)
def test_broker_commission(commission_type, rate, bags, kg, taxable, expected):
    assert broker_commission(commission_type, rate, bags, kg, taxable) == Decimal(expected)


@pytest.mark.parametrize(
    ("profit", "sale_amount", "received", "expected"),
    [
        ("1000", "10000", "2500", ("250.00", "750.00")),
        ("1000", "10000", "12000", ("1000.00", "0.00")),
        ("-500", "10000", "0", ("-500.00", "0.00")),
        (None, "10000", "0", (None, None)),
        ("1000", "0", "50", ("0.00", "1000.00")),
    ],
)
def test_earned_profit(profit, sale_amount, received, expected):
    assert earned_profit(profit, sale_amount, received) == tuple(
        Decimal(value) if value is not None else None for value in expected
    )


@pytest.mark.parametrize(
    ("received", "due", "expected"),
    [
        ("0", "10", "due"),
        ("5", "5", "partial"),
        ("10", "0", "paid"),
        ("0", "-1", "paid"),
    ],
)
def test_payment_status(received, due, expected):
    assert payment_status(Decimal(received), Decimal(due)) == expected


@pytest.mark.parametrize(
    ("key_id", "key_secret", "enabled"),
    [
        ("", "", False),
        ("key-id", "", False),
        ("", "key-secret", False),
        ("key-id", "key-secret", True),
    ],
)
def test_razorpay_enabled_requires_both_credentials(key_id, key_secret, enabled):
    with override_settings(RAZORPAY_KEY_ID=key_id, RAZORPAY_KEY_SECRET=key_secret):
        assert razorpay_enabled() is enabled
