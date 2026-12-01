from decimal import Decimal
from types import SimpleNamespace

import pytest

from core.models import Product, PurchaseExpense, PurchaseItem
from core.services.costing import line_costing, product_costing, purchase_costing
from core.services.purchase_service import (
    apply_totals,
    compute_totals,
    suggested_tax_type,
)


def purchase_item(*, bags=1, weight=50, price="100", gst="5"):
    return PurchaseItem(
        bag_count=bags,
        bag_weight=weight,
        purchase_price=Decimal(price),
        gst_percent=Decimal(gst),
    )


@pytest.mark.parametrize(
    ("tax_type", "cgst", "sgst", "igst"),
    [
        ("cgst_sgst", "125.00", "125.00", "0.00"),
        ("igst", "0.00", "0.00", "250.00"),
        ("none", "0.00", "0.00", "0.00"),
    ],
)
def test_purchase_totals_split_tax_by_bill_type(tax_type, cgst, sgst, igst):
    totals = compute_totals([purchase_item()], tax_type)

    assert totals["goods_amount"] == Decimal("5000.00")
    assert totals["cgst_amount"] == Decimal(cgst)
    assert totals["sgst_amount"] == Decimal(sgst)
    assert totals["igst_amount"] == Decimal(igst)


def test_purchase_discount_is_prorated_before_tax():
    items = [purchase_item(bags=1), purchase_item(bags=1, price="200")]

    totals = compute_totals(items, "cgst_sgst", discount="30")

    assert totals["goods_amount"] == Decimal("15000.00")
    assert totals["discount_amount"] == Decimal("30.00")
    assert totals["taxable_amount"] == Decimal("14970.00")
    assert totals["cgst_amount"] + totals["sgst_amount"] == Decimal("748.50")
    assert [item.taxable_amount for item in items] == [
        Decimal("4990.0"), Decimal("9980.0")
    ]


def test_purchase_discount_is_capped_at_goods_value():
    totals = compute_totals([purchase_item()], "igst", discount="9000")

    assert totals["discount_amount"] == Decimal("5000.00")
    assert totals["taxable_amount"] == Decimal("0.00")
    assert totals["total_amount"] == Decimal("0.00")


def test_no_tax_clears_item_gst_rate_and_amount():
    item = purchase_item(gst="18")

    totals = compute_totals([item], "none")

    assert item.gst_percent == Decimal("0")
    assert item.gst_amount == Decimal("0")
    assert totals["igst_amount"] == Decimal("0.00")


def test_purchase_freight_and_labour_are_added_after_tax():
    totals = compute_totals(
        [purchase_item(bags=1, weight=1, price="10", gst="0")],
        "none",
        freight="1.25",
        labour="2.25",
    )

    assert totals["freight_charge"] == Decimal("1.25")
    assert totals["labour_charge"] == Decimal("2.25")
    assert totals["total_amount"] == Decimal("14.00")
    assert totals["round_off"] == Decimal("0.50")


def test_empty_purchase_handles_discount_and_charges_without_division_by_zero():
    totals = compute_totals([], "cgst_sgst", discount="5", freight="4")

    assert totals["goods_amount"] == Decimal("0.00")
    assert totals["discount_amount"] == Decimal("0.00")
    assert totals["total_amount"] == Decimal("4.00")


def test_apply_totals_updates_purchase_header_and_returns_breakdown():
    purchase = SimpleNamespace()
    items = [purchase_item(bags=2, weight=10, price="20", gst="5")]

    returned = apply_totals(purchase, items, "igst", freight="3")

    assert purchase.tax_type == "igst"
    assert purchase.goods_amount == Decimal("400.00")
    assert purchase.igst_amount == Decimal("20.00")
    assert purchase.total_amount == returned["total_amount"]


@pytest.mark.parametrize(
    ("company_state", "mill_state", "expected"),
    [
        (" Bihar ", "bihar", "cgst_sgst"),
        ("Bihar", "Punjab", "igst"),
        ("", "Punjab", "cgst_sgst"),
    ],
)
def test_suggested_purchase_tax_type(company_state, mill_state, expected):
    company = SimpleNamespace(state=company_state)
    mill = SimpleNamespace(state=mill_state)

    assert suggested_tax_type(company, mill) == expected


@pytest.mark.parametrize(
    ("bags", "weight", "price", "gst", "expected_taxable", "expected_gst"),
    [
        (2, 25, "100", "5", "5000.00", "250.00"),
        (1, 50, "99.99", "18", "4999.50", "899.91"),
        (0, 50, "100", "5", "0.00", "0.00"),
    ],
)
def test_purchase_item_computes_quantity_and_line_amounts(
    bags, weight, price, gst, expected_taxable, expected_gst
):
    item = purchase_item(bags=bags, weight=weight, price=price, gst=gst)

    assert item.compute() is item
    assert item.total_kg == Decimal(bags * weight)
    assert item.taxable_amount == Decimal(expected_taxable)
    assert item.gst_amount == Decimal(expected_gst)
    assert item.line_total == Decimal(expected_taxable) + Decimal(expected_gst)


def test_purchase_costing_includes_mill_charges_and_own_expenses():
    purchase = SimpleNamespace(
        taxable_amount=Decimal("10000"),
        freight_charge=Decimal("300"),
        labour_charge=Decimal("200"),
        own_expense_total=Decimal("500"),
        total_kg=Decimal("100"),
        total_bags=2,
        gst_amount=Decimal("500"),
        company=SimpleNamespace(default_margin_percent=Decimal("10")),
    )

    result = purchase_costing(purchase)

    assert result["landed_cost"] == Decimal("11000.00")
    assert result["cost_per_kg"] == Decimal("110.00")
    assert result["suggested_per_kg"] == Decimal("121.00")
    assert result["suggested_per_bag"] == Decimal("6050.00")
    assert result["gst_excluded"] == Decimal("500")


def test_purchase_costing_handles_zero_bags_and_zero_quantity():
    purchase = SimpleNamespace(
        taxable_amount=Decimal("500"),
        freight_charge=Decimal("0"),
        labour_charge=Decimal("0"),
        own_expense_total=Decimal("0"),
        total_kg=Decimal("0"),
        total_bags=0,
        gst_amount=Decimal("0"),
        company=SimpleNamespace(default_margin_percent=Decimal("8")),
    )

    result = purchase_costing(purchase)

    assert result["bill_rate_per_kg"] == Decimal("0.00")
    assert result["cost_per_kg"] == Decimal("0.00")
    assert result["average_bag_weight"] == Decimal("0.00")


@pytest.mark.django_db
def test_line_costing_spreads_shared_costs_by_line_value(rice_stock):
    first = rice_stock.lot
    first.compute()
    first.save()
    second_product = Product.objects.create(
        company=rice_stock.company,
        rice_name="Sona",
        hsn_code="10063020",
        gst_percent=5,
    )
    second = PurchaseItem.objects.create(
        purchase=rice_stock.purchase,
        product=second_product,
        bag_weight=50,
        bag_count=5,
        purchase_price=Decimal("200"),
        gst_percent=Decimal("5"),
    )
    second.compute()
    second.save()
    rice_stock.purchase.taxable_amount = Decimal("100000")
    rice_stock.purchase.freight_charge = Decimal("2000")
    rice_stock.purchase.save()
    PurchaseExpense.objects.create(
        purchase=rice_stock.purchase,
        category=PurchaseExpense.OTHER,
        amount=Decimal("1000"),
    )

    rows = line_costing(rice_stock.purchase, margin_percent=10)

    assert [row["share_of_expenses"] for row in rows] == [
        Decimal("1500.00"), Decimal("1500.00")
    ]
    assert [row["cost_per_kg"] for row in rows] == [
        Decimal("103.00"), Decimal("206.00")
    ]
    assert rows[0]["suggested_per_kg"] == Decimal("113.30")


@pytest.mark.django_db
def test_product_costing_returns_weighted_cost_and_selling_suggestion(rice_stock):
    rice_stock.lot.compute()
    rice_stock.lot.save()
    rice_stock.purchase.taxable_amount = Decimal("50000")
    rice_stock.purchase.freight_charge = Decimal("500")
    rice_stock.purchase.save()

    result = product_costing(rice_stock.company, rice_stock.product, margin_percent=10)

    assert result["total_kg_bought"] == Decimal("500.00")
    assert result["total_cost"] == Decimal("50500.00")
    assert result["cost_per_kg"] == Decimal("101.00")
    assert result["suggested_per_kg"] == Decimal("111.10")


@pytest.mark.django_db
def test_product_costing_with_no_purchases_returns_zero(rice_stock):
    other = Product.objects.create(
        company=rice_stock.company,
        rice_name="Unpurchased",
        hsn_code="10063030",
        gst_percent=5,
    )

    result = product_costing(rice_stock.company, other)

    assert result["total_kg_bought"] == Decimal("0.00")
    assert result["total_cost"] == Decimal("0.00")
    assert result["suggested_per_kg"] == Decimal("0.00")
