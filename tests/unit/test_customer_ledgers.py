from datetime import date
from decimal import Decimal
from types import SimpleNamespace

import pytest

from core.services import customer_ledger


def fake_sale(
    sale_id,
    total,
    *,
    paid="0",
    net_receivable=None,
    broker_id=None,
    collect_from="customer",
):
    return SimpleNamespace(
        id=sale_id,
        total_amount=Decimal(total),
        net_receivable=Decimal(net_receivable) if net_receivable is not None else None,
        advance_received=Decimal(paid),
        advance_mode="cash",
        due_date=None,
        broker_id=broker_id,
        collect_from=collect_from,
        sale_date=date(2026, 5, 1),
        invoice_no=f"INV-{sale_id}",
        total_bags=0,
        customer_name="Buyer",
        items=SimpleNamespace(all=lambda: []),
    )


@pytest.mark.parametrize(
    ("net_receivable", "total", "expected"),
    [
        (None, "100.00", "100.00"),
        ("0", "100.00", "100.00"),
        ("75.00", "100.00", "75.00"),
    ],
)
def test_receivable_uses_settlement_or_invoice_fallback(net_receivable, total, expected):
    assert customer_ledger.receivable(
        fake_sale(1, total, net_receivable=net_receivable)
    ) == Decimal(expected)


@pytest.mark.parametrize(
    ("broker_id", "collect_from", "expected"),
    [
        (None, "customer", False),
        (3, "customer", False),
        (3, "broker", True),
    ],
)
def test_collected_by_broker_requires_broker_collection(broker_id, collect_from, expected):
    assert customer_ledger.collected_by_broker(
        fake_sale(1, "100", broker_id=broker_id, collect_from=collect_from)
    ) is expected


def test_customer_settlement_applies_on_account_receipt_to_opening_first():
    sale = fake_sale(1, "100")
    payment = SimpleNamespace(
        sale_id=None,
        amount=Decimal("70"),
        payment_date=date(2026, 5, 2),
        id=1,
        payment_mode="cash",
        sale=None,
    )

    result = customer_ledger._settle([sale], [payment], Decimal("50"))

    assert result["opening_paid"] == Decimal("50")
    assert result["opening_due"] == Decimal("0")
    assert result["rows"][0]["applied_from_account"] == Decimal("20")
    assert result["rows"][0]["due"] == Decimal("80")
    assert result["advance"] == Decimal("0")


def test_customer_settlement_carries_invoice_overpayment_to_next_sale():
    first = fake_sale(1, "100", paid="130")
    second = fake_sale(2, "80")

    result = customer_ledger._settle([first, second], [], Decimal("0"))

    assert result["rows"][0]["due"] == Decimal("0")
    assert result["rows"][1]["paid"] == Decimal("30")
    assert result["rows"][1]["due"] == Decimal("50")
