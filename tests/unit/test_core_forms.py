from datetime import timedelta
from decimal import Decimal

import pytest
from django.utils import timezone

from core.forms import (
    BrokerForm,
    CompanyForm,
    CompanyRegistrationForm,
    CustomerForm,
    MillForm,
    PurchaseForm,
    PurchaseItemForm,
    ReceiptForm,
    SaleForm,
    SaleItemFormSet,
    SettlementForm,
)
from core.models import Broker, Customer, Purchase, Sale


@pytest.mark.django_db
def test_registration_form_rejects_duplicate_fields_and_mismatched_passwords(rice_stock):
    Customer.objects.create(company=rice_stock.company, customer_name="Existing customer")
    from django.contrib.auth.models import User

    User.objects.create_user(username="taken-name", email="taken@example.com")

    base = {
        "company_name": "A New Company",
        "owner_name": "Owner",
        "email": "new@example.com",
        "mobile": "9876543210",
        "username": "new-owner",
        "password1": "Uncommon-Rice!Password-2026",
        "password2": "Uncommon-Rice!Password-2026",
    }
    valid = CompanyRegistrationForm(base)
    assert valid.is_valid(), valid.errors

    duplicate = {**base, "username": "taken-name", "email": "taken@example.com"}
    form = CompanyRegistrationForm(duplicate)
    assert not form.is_valid()
    assert "username" in form.errors
    assert "email" in form.errors

    mismatch = CompanyRegistrationForm({**base, "password2": "different"})
    assert not mismatch.is_valid()
    assert "__all__" in mismatch.errors


@pytest.mark.django_db
def test_company_form_prevents_duplicate_names_but_allows_editing_same_company(rice_stock):
    values = {
        "company_name": rice_stock.company.company_name,
        "owner_name": rice_stock.company.owner_name,
        "email": rice_stock.company.email,
        "mobile": rice_stock.company.mobile,
        "gst_number": "",
        "address": "",
        "city": "",
        "state": "",
        "country": "India",
        "pincode": "",
        "subscription_start": rice_stock.company.subscription_start.isoformat(),
        "subscription_end": rice_stock.company.subscription_end.isoformat(),
        "is_active": "on",
    }
    duplicate = CompanyForm(values)
    assert not duplicate.is_valid()
    assert "company_name" in duplicate.errors

    edit = CompanyForm(values, instance=rice_stock.company)
    assert edit.is_valid(), edit.errors


@pytest.mark.django_db
def test_mill_and_customer_forms_normalize_phone_and_validate_mobile_gstin(rice_stock):
    mill_form = MillForm(
        {
            "mill_name": "  New Mill ",
            "mobile": "+91 98765-43210",
            "gst_number": "10AABCS1234K1Z5",
            "opening_balance": "0",
        },
        company=rice_stock.company,
    )
    assert mill_form.is_valid(), mill_form.errors
    assert mill_form.cleaned_data["mill_name"] == "New Mill"
    assert mill_form.cleaned_data["mobile"] == "9876543210"
    assert mill_form.cleaned_data["gst_number"] == "10AABCS1234K1Z5"

    duplicate = MillForm(
        {"mill_name": rice_stock.mill.mill_name, "mobile": "9876543210", "opening_balance": "0"},
        company=rice_stock.company,
    )
    assert not duplicate.is_valid()
    assert "mill_name" in duplicate.errors

    bad_mobile = MillForm(
        {"mill_name": "Another Mill", "mobile": "123", "opening_balance": "0"},
        company=rice_stock.company,
    )
    assert not bad_mobile.is_valid()
    assert "mobile" in bad_mobile.errors

    customer = CustomerForm(
        {"customer_name": "  New Buyer ", "mobile": "098765 43210", "gst_number": "not gst"}
    )
    assert not customer.is_valid()
    assert customer.errors["gst_number"]
    assert customer.cleaned_data["customer_name"] == "New Buyer"


@pytest.mark.django_db
def test_broker_form_checks_duplicate_name_phone_and_nonnegative_amounts(rice_stock):
    Broker.objects.create(company=rice_stock.company, broker_name="Existing broker")
    form = BrokerForm(
        {
            "broker_name": " Existing broker ",
            "mobile": "9876543210",
            "commission_type": Broker.PER_KG,
            "commission_rate": "-1",
            "default_cash_discount_percent": "0",
            "opening_balance": "-10",
        },
        company=rice_stock.company,
    )
    assert not form.is_valid()
    assert {"broker_name", "commission_rate", "opening_balance"} <= set(form.errors)

    blank_mobile = BrokerForm(
        {
            "broker_name": "No phone broker",
            "commission_type": Broker.PER_BAG,
            "commission_rate": "0.5",
            "default_cash_discount_percent": "0",
            "opening_balance": "0",
        },
        company=rice_stock.company,
    )
    assert blank_mobile.is_valid(), blank_mobile.errors
    assert blank_mobile.cleaned_data["mobile"] == ""


@pytest.mark.django_db
def test_purchase_form_checks_future_date_duplicate_bill_and_payment_mode(rice_stock):
    today = timezone.localdate()
    data = {
        "mill": str(rice_stock.mill.pk),
        "invoice_no": "  UNLISTED-002  ",
        "purchase_date": today.isoformat(),
        "tax_type": Purchase.NO_TAX,
        "amount_paid_now": "25.00",
        "payment_mode": "",
    }
    form = PurchaseForm(data, company=rice_stock.company)
    assert not form.is_valid()
    assert "payment_mode" in form.errors
    assert form.cleaned_data["invoice_no"] == "UNLISTED-002"

    duplicate = PurchaseForm(
        {**data, "amount_paid_now": "", "invoice_no": "mill-001"},
        company=rice_stock.company,
    )
    assert not duplicate.is_valid()
    assert "__all__" in duplicate.errors

    future = PurchaseForm(
        {**data, "purchase_date": (today + timedelta(days=1)).isoformat(), "invoice_no": ""},
        company=rice_stock.company,
    )
    assert not future.is_valid()
    assert "purchase_date" in future.errors


@pytest.mark.django_db
def test_purchase_item_form_ignores_blank_row_and_requires_complete_nonblank_row(rice_stock):
    blank = PurchaseItemForm(
        {"product": "", "bag_weight": "", "bag_count": "", "purchase_price": "", "gst_percent": ""},
        company=rice_stock.company,
    )
    assert blank.is_valid(), blank.errors

    incomplete = PurchaseItemForm(
        {
            "product": str(rice_stock.product.pk),
            "bag_weight": "50",
            "bag_count": "2",
            "purchase_price": "0",
            "gst_percent": "5",
        },
        company=rice_stock.company,
    )
    assert not incomplete.is_valid()
    assert "purchase_price" in incomplete.errors


def _sale_values(customer, today):
    return {
        "customer": str(customer.pk),
        "sale_date": today.isoformat(),
        "due_date": "",
        "tax_type": Sale.NO_TAX,
        "vehicle_number": "  br 01 ab 1234 ",
        "driver_mobile": "+91 98765-43210",
        "advance_received": "20",
        "advance_mode": "",
        "cash_discount_percent": "0",
        "transport_rate_per_ton": "0",
        "transport_paid_by_dealer": "0",
        "transport_paid_by_customer": "0",
        "broker_commission_rate": "0",
        "loading_charge": "0",
    }


@pytest.mark.django_db
def test_sale_form_normalizes_direct_sale_and_checks_advance_due_date_and_broker_defaults(rice_stock):
    today = timezone.localdate()
    customer = Customer.objects.create(company=rice_stock.company, customer_name="Buyer")
    direct = SaleForm(_sale_values(customer, today), company=rice_stock.company)
    assert not direct.is_valid()
    assert "advance_mode" in direct.errors
    assert direct.cleaned_data["vehicle_number"] == "BR 01 AB 1234"
    assert direct.cleaned_data["driver_mobile"] == "9876543210"
    assert direct.cleaned_data["collect_from"] == Sale.COLLECT_FROM_CUSTOMER

    broker = Broker.objects.create(
        company=rice_stock.company,
        broker_name="Broker",
        commission_type=Broker.PER_BAG,
        commission_rate=Decimal("3"),
    )
    broker_data = {
        **_sale_values(customer, today),
        "advance_received": "",
        "advance_mode": "",
        "due_date": (today - timedelta(days=1)).isoformat(),
        "broker": str(broker.pk),
        "collect_from": "",
        "broker_commission_type": "",
    }
    broker_form = SaleForm(broker_data, company=rice_stock.company)
    assert not broker_form.is_valid()
    assert "due_date" in broker_form.errors
    assert broker_form.cleaned_data["collect_from"] == Sale.COLLECT_FROM_BROKER
    assert broker_form.cleaned_data["broker_commission_type"] == Broker.PER_BAG


@pytest.mark.django_db
def test_sale_item_formset_requires_a_line_and_returns_unsaved_filled_items(rice_stock):
    customer = Customer.objects.create(company=rice_stock.company, customer_name="Buyer")
    sale = Sale.objects.create(
        company=rice_stock.company,
        customer=customer,
        customer_name=customer.customer_name,
        sale_date=timezone.localdate(),
        total_quantity_kg=0,
        taxable_amount=0,
        gst_amount=0,
        total_amount=0,
        balance_amount=0,
    )
    prefix = "items"
    blank_data = {f"{prefix}-TOTAL_FORMS": "1", f"{prefix}-INITIAL_FORMS": "0"}
    empty = SaleItemFormSet(blank_data, instance=sale, prefix=prefix, form_kwargs={"company": rice_stock.company})
    assert not empty.is_valid()
    assert empty.non_form_errors()

    filled_data = {
        **blank_data,
        f"{prefix}-0-product": str(rice_stock.product.pk),
        f"{prefix}-0-bag_weight": "50",
        f"{prefix}-0-bag_count": "2",
        f"{prefix}-0-rate_per_kg": "30",
        f"{prefix}-0-gst_percent": "5",
        f"{prefix}-0-purchase_item": "",
    }
    filled = SaleItemFormSet(
        filled_data, instance=sale, prefix=prefix, form_kwargs={"company": rice_stock.company}
    )
    assert filled.is_valid(), filled.errors
    item, = filled.filled_items()
    assert (item.bag_count, item.bag_weight, item.rate_per_kg) == (2, 50, Decimal("30"))
    assert item.pk is None


@pytest.mark.django_db
def test_settlement_form_checks_weights_and_receipt_rejects_future_payment(rice_stock):
    customer = Customer.objects.create(company=rice_stock.company, customer_name="Buyer")
    sale = Sale.objects.create(
        company=rice_stock.company,
        customer=customer,
        customer_name=customer.customer_name,
        sale_date=timezone.localdate() - timedelta(days=1),
        total_quantity_kg=Decimal("100"),
        taxable_amount=100,
        gst_amount=0,
        total_amount=100,
        balance_amount=100,
    )
    settlement = SettlementForm(
        {
            "unload_date": timezone.localdate().isoformat(),
            "received_weight_kg": "106",
            "cash_discount_percent": "101",
        },
        instance=sale,
    )
    assert not settlement.is_valid()
    assert {"received_weight_kg", "cash_discount_percent"} <= set(settlement.errors)

    receipt = ReceiptForm(
        {
            "amount": "10",
            "payment_mode": "Cash",
            "payment_date": (timezone.localdate() + timedelta(days=1)).isoformat(),
            "notes": "",
        }
    )
    assert not receipt.is_valid()
    assert "payment_date" in receipt.errors
