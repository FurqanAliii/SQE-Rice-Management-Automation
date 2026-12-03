from datetime import date
from decimal import Decimal

import pytest
from django.test import override_settings

from core.context_processors import _compute_version
from core.models import (
    Broker,
    Customer,
    InvoiceSequence,
    Payment,
    PurchaseExpense,
    Sale,
    SaleItem,
    SaleLot,
)


@pytest.mark.django_db
def test_model_string_helpers_and_phone_digits_fallback(rice_stock):
    company = rice_stock.company
    customer = Customer.objects.create(
        company=company,
        customer_name="Buyer",
        mobile="(+1) 23-45",
    )
    mill = rice_stock.mill
    mill.mobile = "123-45"
    mill.save(update_fields=["mobile"])
    broker = Broker.objects.create(
        company=company,
        broker_name="Broker",
        mobile="123-45",
    )

    assert str(company) == company.company_name
    assert str(customer) == "Buyer"
    assert customer.whatsapp_number == "12345"
    assert str(mill) == "Test Rice Mill"
    assert mill.whatsapp_number == "12345"
    assert str(rice_stock.purchase) == "MILL-001 - Test Rice Mill"
    assert str(rice_stock.lot) == "Basmati x 10 bags"
    assert str(broker) == "Broker"
    assert broker.whatsapp_number == "12345"

    rice_stock.lot.compute(discount_share=Decimal("100000"))
    assert rice_stock.lot.taxable_amount == Decimal("0")
    assert rice_stock.lot.gst_amount == Decimal("0")

    sale = Sale.objects.create(
        company=company,
        customer=customer,
        customer_name=customer.customer_name,
        sale_date=date.today(),
        invoice_no="SALE-COVERAGE",
        total_quantity_kg=0,
        taxable_amount=0,
        gst_amount=0,
        total_amount=0,
        balance_amount=0,
    )
    sale_item = SaleItem.objects.create(
        sale=sale,
        product=rice_stock.product,
        bag_weight=50,
        bag_count=1,
        rate_per_kg=Decimal("20"),
        gst_percent=0,
    )
    sale_lot = SaleLot.objects.create(
        sale=sale,
        sale_item=sale_item,
        purchase_item=rice_stock.lot,
        mill=mill,
        bag_count=1,
    )
    payment = Payment.objects.create(
        company=company,
        related_type="sale",
        sale=sale,
        amount=Decimal("10"),
        payment_mode="Cash",
        payment_date=date.today(),
    )
    sequence = InvoiceSequence.objects.create(
        company=company,
        key="SALE-COVERAGE",
        last_number=1,
    )
    expense = PurchaseExpense.objects.create(
        purchase=rice_stock.purchase,
        category=PurchaseExpense.TRANSPORT,
        amount=Decimal("5"),
    )

    assert str(sale) == "SALE-COVERAGE - Buyer"
    assert str(sale_item) == "SALE-COVERAGE - Basmati x 1"
    assert str(sale_lot) == f"SALE-COVERAGE: 1 bags from {rice_stock.lot.pk}"
    assert str(payment) == "sale payment - 10"
    assert str(sequence) == f"{company.pk}:SALE-COVERAGE = 1"
    assert str(expense) == "Transport / freight - 5"


def test_asset_version_skips_assets_that_do_not_exist(monkeypatch, tmp_path):
    import core.context_processors as context_processors

    monkeypatch.setattr(context_processors, "_ASSETS", ["missing-file.css"])
    with override_settings(BASE_DIR=tmp_path):
        assert _compute_version() == "0"
