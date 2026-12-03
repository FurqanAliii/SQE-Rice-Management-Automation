from datetime import date
from decimal import Decimal

import pytest
from django.contrib.auth.models import User

from core.models import Broker, Customer, Payment, PurchaseExpense, Sale, SaleItem, UserProfile


@pytest.mark.django_db
def test_customer_contact_and_address_properties(rice_stock):
    customer = Customer.objects.create(
        company=rice_stock.company,
        customer_name="Buyer",
        mobile="+91 98765-43210",
        billing_address="  10 Market Road ",
        city=" Patna ",
        state=" Bihar ",
        pincode="800001",
    )
    assert customer.whatsapp_number == "919876543210"
    assert customer.full_billing_address == "10 Market Road, Patna, Bihar, 800001"
    assert customer.full_shipping_address == customer.full_billing_address

    customer.shipping_address = "  Warehouse  "
    customer.mobile = "123"
    assert customer.full_shipping_address == "Warehouse"
    assert customer.whatsapp_number == "123"


@pytest.mark.django_db
def test_purchase_properties_aggregate_payments_items_and_own_expenses(rice_stock):
    purchase = rice_stock.purchase
    lot = rice_stock.lot
    lot.total_kg = Decimal("500")
    lot.save(update_fields=["total_kg"])

    Payment.objects.create(
        company=rice_stock.company,
        related_type="purchase",
        purchase=purchase,
        mill=rice_stock.mill,
        amount=Decimal("1000"),
        payment_mode="Cash",
        payment_date=date.today(),
    )
    PurchaseExpense.objects.create(
        purchase=purchase,
        category=PurchaseExpense.TRANSPORT,
        amount=Decimal("125.50"),
    )

    assert purchase.gst_amount == Decimal("2500")
    assert purchase.paid_amount == Decimal("1000")
    assert purchase.due_amount == Decimal("51500")
    assert purchase.total_bags == 10
    assert purchase.total_kg == Decimal("500")
    assert purchase.own_expense_total == Decimal("125.50")
    assert purchase.mill_charge_total == 0

    purchase.total_amount = Decimal("500")
    assert purchase.due_amount == 0


@pytest.mark.django_db
def test_sale_and_sale_item_properties_calculate_transport_weight_and_tax(rice_stock):
    customer = Customer.objects.create(company=rice_stock.company, customer_name="Buyer")
    sale = Sale.objects.create(
        company=rice_stock.company,
        customer=customer,
        customer_name="Buyer",
        sale_date=date.today(),
        freight_borne_by=Sale.FREIGHT_US,
        transport_charge=Decimal("150"),
        transport_paid_by_dealer=Decimal("50"),
        transport_paid_by_customer=Decimal("25"),
        tax_type=Sale.CGST_SGST,
        total_quantity_kg=Decimal("1000"),
        taxable_amount=Decimal("30000"),
        gst_percent=5,
        cgst_amount=Decimal("750"),
        sgst_amount=Decimal("750"),
        gst_amount=Decimal("1500"),
        total_amount=Decimal("31500"),
        balance_amount=Decimal("31500"),
        unload_date=date.today(),
        received_weight_kg=Decimal("990"),
    )
    assert sale.transport_due == Decimal("75")
    assert sale.total_ton == Decimal("1")
    assert sale.is_tax_invoice
    assert sale.is_unloaded
    assert sale.weight_loss_kg == Decimal("10")

    item = SaleItem(
        sale=sale,
        product=rice_stock.product,
        bag_weight=50,
        bag_count=2,
        rate_per_kg=Decimal("30"),
        gst_percent=5,
    )
    assert item.compute() is item
    assert item.total_weight == Decimal("100")
    assert item.amount == Decimal("3000.00")
    assert item.gst_amount == Decimal("150.00")
    assert item.line_total == Decimal("3150.00")

    sale.received_weight_kg = None
    sale.tax_type = Sale.NO_TAX
    assert sale.weight_loss_kg is None
    assert not sale.is_tax_invoice


@pytest.mark.django_db
def test_mill_broker_and_profile_helpers(rice_stock):
    mill = rice_stock.mill
    assert mill.whatsapp_number == "919876543212"
    assert mill.can_be_deleted() is False

    broker = Broker.objects.create(company=rice_stock.company, broker_name="Broker", mobile="9876543213")
    assert broker.whatsapp_number == "919876543213"
    assert broker.can_be_deleted()
    user = User.objects.create_user(username="profile-helper")
    profile = UserProfile.objects.create(user=user, company=rice_stock.company, role="owner")
    assert str(profile) == "profile-helper"
    assert str(broker) == "Broker"
    assert str(rice_stock.product) == "Basmati"
