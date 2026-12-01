from datetime import date, timedelta
from decimal import Decimal
from types import SimpleNamespace

import pytest

from core.models import Broker, Customer, Sale, SaleItem
from core.services.sale_service import (
    StockError,
    allocate,
    apply_settlement,
    compute_totals,
    product_stock,
    sale_profit,
    settlement,
    stock_lots,
)


def sale_line(product, *, bags=1, weight=50, rate="120", gst="5", lot=None):
    return SaleItem(
        product=product,
        product_id=product.id,
        purchase_item=lot,
        purchase_item_id=lot.id if lot else None,
        bag_count=bags,
        bag_weight=weight,
        rate_per_kg=Decimal(rate),
        gst_percent=Decimal(gst),
    )


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("tax_type", "tax_field", "tax_value"),
    [
        (Sale.CGST_SGST, "cgst_amount", Decimal("750.00")),
        (Sale.IGST, "igst_amount", Decimal("1500.00")),
        (Sale.NO_TAX, "gst_amount", Decimal("0.00")),
    ],
)
def test_sale_totals_calculate_gst_and_bag_quantity(
    rice_stock, tax_type, tax_field, tax_value
):
    item = sale_line(rice_stock.product, bags=5)

    totals = compute_totals([item], tax_type)

    assert totals["total_bags"] == 5
    assert totals["total_quantity_kg"] == Decimal("250.00")
    assert totals[tax_field] == tax_value
    if tax_type == Sale.NO_TAX:
        assert item.gst_percent == Decimal("0")
    expected_total = Decimal("30000.00") if tax_type == Sale.NO_TAX else Decimal("31500.00")
    assert totals["total_amount"] == expected_total


@pytest.mark.django_db
def test_sale_totals_mix_gst_rates_and_mark_header_rate_zero(rice_stock):
    from core.models import Product

    other = Product.objects.create(
        company=rice_stock.company,
        rice_name="Different GST",
        hsn_code="10063020",
        gst_percent=12,
    )
    totals = compute_totals(
        [sale_line(rice_stock.product, gst="5"), sale_line(other, gst="12")],
        Sale.IGST,
    )

    assert totals["gst_percent"] == Decimal("0")
    assert totals["igst_amount"] == Decimal("1020.00")


@pytest.mark.django_db
def test_stock_lots_returns_oldest_first_and_remaining_bags(rice_stock):
    lots = stock_lots(rice_stock.company)

    assert len(lots) == 1
    assert lots[0].id == rice_stock.lot.id
    assert lots[0].bags_left == 10


@pytest.mark.django_db
def test_product_stock_tracks_product_and_bag_weight(rice_stock):
    assert product_stock(rice_stock.company) == {
        (rice_stock.product.id, 50): 10
    }


@pytest.mark.django_db
def test_allocate_fifo_takes_requested_bags_from_oldest_lot(rice_stock):
    item = sale_line(rice_stock.product, bags=4)

    plan = allocate(rice_stock.company, [item])

    assert [(lot.id, bags) for lot, bags in plan[0]] == [(rice_stock.lot.id, 4)]


@pytest.mark.django_db
def test_allocate_selected_lot_rejects_mismatched_product(rice_stock):
    from core.models import Product

    other = Product.objects.create(
        company=rice_stock.company,
        rice_name="Other Rice",
        hsn_code="10063020",
        gst_percent=5,
    )

    with pytest.raises(StockError, match="does not match"):
        allocate(
            rice_stock.company,
            [sale_line(other, bags=1, lot=rice_stock.lot)],
        )


@pytest.mark.django_db
def test_allocate_rejects_request_exceeding_available_stock(rice_stock):
    with pytest.raises(StockError, match="only 10 bags in stock"):
        allocate(rice_stock.company, [sale_line(rice_stock.product, bags=11)])


@pytest.mark.django_db
def test_allocate_rejects_incompatible_bag_weight(rice_stock):
    with pytest.raises(StockError):
        allocate(
            rice_stock.company,
            [sale_line(rice_stock.product, bags=1, weight=25)],
        )


@pytest.mark.django_db
def test_allocate_fills_lines_from_multiple_lots_fifo(rice_stock):
    from core.models import Purchase, PurchaseItem

    later_purchase = Purchase.objects.create(
        company=rice_stock.company,
        mill=rice_stock.mill,
        invoice_no="MILL-002",
        purchase_date=rice_stock.purchase.purchase_date + timedelta(days=1),
        total_amount=Decimal("25000"),
    )
    later_lot = PurchaseItem.objects.create(
        purchase=later_purchase,
        product=rice_stock.product,
        bag_weight=50,
        bag_count=5,
        purchase_price=Decimal("110"),
        gst_percent=5,
    )
    item = sale_line(rice_stock.product, bags=12)

    plan = allocate(rice_stock.company, [item])

    assert [(lot.id, bags) for lot, bags in plan[0]] == [
        (rice_stock.lot.id, 10),
        (later_lot.id, 2),
    ], [
        (lot.id, lot.purchase.purchase_date, bags)
        for lot, bags in plan[0]
    ]


@pytest.mark.django_db
def test_settlement_accounts_for_weight_loss_cash_discount_and_brokerage(rice_stock):
    broker = Broker.objects.create(
        company=rice_stock.company,
        broker_name="Test Broker",
        commission_type=Broker.PER_BAG,
        commission_rate=Decimal("2"),
    )
    sale = Sale(
        company=rice_stock.company,
        broker=broker,
        broker_id=broker.id,
        collect_from=Sale.COLLECT_FROM_BROKER,
        broker_paid_by=Sale.BROKER_PAID_BY_US,
        freight_borne_by=Sale.FREIGHT_SEPARATE,
        total_quantity_kg=Decimal("100"),
        loading_weight_kg=Decimal("100"),
        received_weight_kg=Decimal("90"),
        total_amount=Decimal("10000"),
        taxable_amount=Decimal("9500"),
        total_bags=2,
        broker_commission_type=Broker.PER_BAG,
        broker_commission_rate=Decimal("2"),
        cash_discount_percent=Decimal("5"),
        other_deductions=Decimal("10"),
    )

    result = settlement(sale)

    assert result["weight_loss_kg"] == Decimal("10.00")
    assert result["party_value"] == Decimal("9000.00")
    assert result["cash_discount"] == Decimal("450.00")
    assert result["brokerage_cut"] == Decimal("4.00")
    assert result["net_receivable"] == Decimal("8536.00")


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("freight_borne_by", "paid_by_us", "paid_by_party", "adjustment", "freight_cost"),
    [
        (Sale.FREIGHT_US, "100", "40", "-40.00", "140.00"),
        (Sale.FREIGHT_CUSTOMER, "100", "40", "100.00", "0.00"),
        (Sale.FREIGHT_SEPARATE, "100", "40", "0.00", "0.00"),
    ],
)
def test_settlement_freight_rules(
    rice_stock, freight_borne_by, paid_by_us, paid_by_party, adjustment, freight_cost
):
    sale = Sale(
        freight_borne_by=freight_borne_by,
        total_quantity_kg=Decimal("1000"),
        total_amount=Decimal("10000"),
        taxable_amount=Decimal("10000"),
        transport_paid_by_dealer=Decimal(paid_by_us),
        transport_paid_by_customer=Decimal(paid_by_party),
    )

    result = settlement(sale)

    assert result["freight_adjustment"] == Decimal(adjustment)
    assert result["freight_cost"] == Decimal(freight_cost)


@pytest.mark.django_db
def test_apply_settlement_persists_receivable_and_advance_balance(rice_stock):
    sale = Sale(
        total_quantity_kg=Decimal("100"),
        total_amount=Decimal("1000"),
        taxable_amount=Decimal("1000"),
        advance_received=Decimal("200"),
        other_deductions=Decimal("50"),
    )

    result = apply_settlement(sale)

    assert sale.net_receivable == result["net_receivable"] == Decimal("950.00")
    assert sale.balance_amount == Decimal("750.00")


@pytest.mark.django_db
def test_sale_profit_is_unknown_without_lot_costs(rice_stock):
    customer = Customer.objects.create(
        company=rice_stock.company,
        customer_name="Buyer",
    )
    sale = Sale.objects.create(
        company=rice_stock.company,
        customer=customer,
        customer_name=customer.customer_name,
        sale_date=date(2026, 11, 5),
        total_quantity_kg=Decimal("100"),
        taxable_amount=Decimal("10000"),
        gst_amount=Decimal("0"),
        total_amount=Decimal("10000"),
        balance_amount=Decimal("10000"),
    )

    result = sale_profit(sale)

    assert result["cost"] is None
    assert result["profit"] is None
