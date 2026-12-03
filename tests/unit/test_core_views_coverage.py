from datetime import timedelta
from decimal import Decimal
from io import BytesIO
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from django.contrib.auth.models import User
from django.contrib.messages.storage.fallback import FallbackStorage
from django.core.files.uploadedfile import SimpleUploadedFile
from django.http import HttpResponse
from django.test import RequestFactory
from django.urls import reverse
from django.utils import timezone

from core.models import (
    Broker,
    Customer,
    Mill,
    Payment,
    Product,
    Purchase,
    PurchaseExpense,
    PurchaseItem,
    Sale,
    SaleItem,
    SaleLot,
    UserProfile,
)


def sign_in(client, company, *, role="owner"):
    user = User.objects.create_user(
        username=f"view-owner-{company.pk}", password="test-password"
    )
    UserProfile.objects.create(user=user, company=company, role=role)
    client.force_login(user)
    return user


def make_customer(company, name="Buyer"):
    return Customer.objects.create(
        company=company,
        customer_name=name,
        state="Bihar",
        billing_address="Main Road",
    )


def make_sale(company, customer, *, broker=None, invoice="SALE-001", unloaded=False):
    today = timezone.localdate()
    sale = Sale.objects.create(
        company=company,
        invoice_no=invoice,
        customer=customer,
        customer_name=customer.customer_name,
        sale_date=today - timedelta(days=1),
        due_date=today - timedelta(days=1),
        total_bags=2,
        total_quantity_kg=Decimal("100"),
        taxable_amount=Decimal("12000"),
        gst_amount=Decimal("0"),
        total_amount=Decimal("12000"),
        balance_amount=Decimal("12000"),
        net_receivable=Decimal("12000"),
        broker=broker,
        unload_date=today if unloaded else None,
        received_weight_kg=Decimal("100") if unloaded else None,
    )
    return sale


def make_sale_with_stock(rice_stock, customer, *, broker=None, invoice="SALE-001"):
    sale = make_sale(rice_stock.company, customer, broker=broker, invoice=invoice)
    item = SaleItem.objects.create(
        sale=sale,
        product=rice_stock.product,
        mill=rice_stock.mill,
        bag_weight=50,
        bag_count=2,
        rate_per_kg=Decimal("120"),
        gst_percent=Decimal("0"),
        total_weight=Decimal("100"),
        amount=Decimal("12000"),
        gst_amount=Decimal("0"),
        line_total=Decimal("12000"),
    )
    SaleLot.objects.create(
        sale=sale,
        sale_item=item,
        purchase_item=rice_stock.lot,
        mill=rice_stock.mill,
        bag_count=2,
        total_kg=Decimal("100"),
        buy_rate_per_kg=rice_stock.lot.purchase_price,
        cost_per_kg=rice_stock.lot.purchase_price,
        cost_amount=Decimal("10000"),
    )
    return sale


def receipt_data(amount="100", **overrides):
    return {
        "amount": amount,
        "payment_mode": "Cash",
        "payment_date": timezone.localdate().isoformat(),
        "notes": "",
        **overrides,
    }


def purchase_post_data(rice_stock, *, invoice="NEW-BILL", paid="0"):
    return {
        "mill": str(rice_stock.mill.pk),
        "invoice_no": invoice,
        "purchase_date": timezone.localdate().isoformat(),
        "tax_type": Purchase.CGST_SGST,
        "discount_amount": "0",
        "notes": "",
        "amount_paid_now": paid,
        "payment_mode": "Cash",
        "transport_amount": "100",
        "transport_by_mill": "on",
        "labour_amount": "25",
        "labour_by_mill": "",
        "expense_other": "10",
        "expense_other_note": "Packing",
        "purchaseitem_set-TOTAL_FORMS": "1",
        "purchaseitem_set-INITIAL_FORMS": "0",
        "purchaseitem_set-0-product": str(rice_stock.product.pk),
        "purchaseitem_set-0-bag_weight": "50",
        "purchaseitem_set-0-bag_count": "2",
        "purchaseitem_set-0-purchase_price": "100",
        "purchaseitem_set-0-gst_percent": "5",
    }


def sale_post_data(rice_stock, customer, *, bag_count="2", invoice=None):
    data = {
        "customer": str(customer.pk),
        "sale_date": timezone.localdate().isoformat(),
        "due_date": "",
        "tax_type": Sale.NO_TAX,
        "advance_received": "",
        "advance_mode": "",
        "items-TOTAL_FORMS": "1",
        "items-INITIAL_FORMS": "0",
        "items-0-product": str(rice_stock.product.pk),
        "items-0-bag_weight": "50",
        "items-0-bag_count": bag_count,
        "items-0-rate_per_kg": "120",
        "items-0-gst_percent": "5",
        "items-0-purchase_item": "",
    }
    if invoice:
        data["invoice_no"] = invoice
    return data


@pytest.mark.django_db
def test_core_product_crud_report_and_delete_rules(client, rice_stock):
    sign_in(client, rice_stock.company)
    assert client.get(reverse("add_product")).status_code == 200
    Product.objects.create(
        company=rice_stock.company, rice_name="Jasmine", hsn_code="10063011", gst_percent=5
    )
    response = client.get(reverse("product_list"), {"q": "10063010"})
    assert response.status_code == 200
    assert list(response.context["products"]) == [rice_stock.product]

    created = client.post(
        reverse("add_product"),
        {"rice_name": "Sona", "hsn_code": "10063020", "gst_percent": "5"},
    )
    sona = Product.objects.get(rice_name="Sona")
    assert created.url == reverse("product_list")
    assert sona.is_active is False

    client.post(
        reverse("edit_product", args=[sona.pk]),
        {"rice_name": "Sona Select", "hsn_code": "10063021", "gst_percent": "12", "is_active": "on"},
    )
    sona.refresh_from_db()
    assert (sona.rice_name, sona.hsn_code, sona.gst_percent, sona.is_active) == (
        "Sona Select", "10063021", 12, True
    )
    assert client.get(reverse("edit_product", args=[sona.pk])).context["product"] == sona

    report = client.get(reverse("product_report", args=[rice_stock.product.pk]))
    assert report.status_code == 200
    assert report.context["total_purchase_bags"] == 10
    assert report.context["current_stock_bags"] == 10

    client.get(reverse("delete_product", args=[sona.pk]))
    removed = client.post(reverse("delete_product", args=[sona.pk]))
    assert removed.url == reverse("product_list")
    assert not Product.objects.filter(pk=sona.pk).exists()

    buyer = make_customer(rice_stock.company)
    sale = make_sale(rice_stock.company, buyer, invoice="SALE-USED")
    SaleItem.objects.create(
        sale=sale, product=rice_stock.product, bag_weight=50, bag_count=1,
        rate_per_kg=Decimal("120"),
    )
    client.post(reverse("delete_product", args=[rice_stock.product.pk]))
    rice_stock.product.refresh_from_db()
    assert rice_stock.product.is_active is False
    assert Product.objects.filter(pk=rice_stock.product.pk).exists()


@pytest.mark.django_db
def test_core_mill_report_renders_statement_and_downloads_exports(
    client, rice_stock, monkeypatch
):
    sign_in(client, rice_stock.company)
    detail = client.get(reverse("mill_report_detail", args=[rice_stock.mill.pk]))
    assert detail.status_code == 200
    assert detail.context["total_purchase"] == rice_stock.purchase.total_amount
    row = detail.context["purchase_rows"][0]
    assert row["total_bags"] == 10
    assert row["single_rate"] == 100.0
    assert detail.context["grand_total_kg"] == Decimal("500.00")

    excel = Mock(return_value=HttpResponse(b"xlsx"))
    pdf = Mock(return_value=HttpResponse(b"pdf"))
    monkeypatch.setattr("core.views.build_excel", excel)
    monkeypatch.setattr("core.views.build_pdf", pdf)
    assert client.get(reverse("mill_report_excel", args=[rice_stock.mill.pk])).content == b"xlsx"
    assert client.get(reverse("mill_report_pdf", args=[rice_stock.mill.pk])).content == b"pdf"
    excel.assert_called_once_with(rice_stock.company, rice_stock.mill)
    pdf.assert_called_once_with(rice_stock.company, rice_stock.mill)


@pytest.mark.django_db
def test_core_login_logout_and_login_failure_states(client, rice_stock):
    login_url = reverse("login")
    assert client.get(login_url).status_code == 200
    assert client.post(login_url, {"username": "bad", "password": "bad"}).status_code == 200

    unconfigured = User.objects.create_user(
        username="unconfigured", password="secret"
    )
    assert client.post(
        login_url, {"username": unconfigured.username, "password": "secret"}
    ).status_code == 200

    inactive_user = User.objects.create_user(username="inactive", password="secret")
    inactive_profile = UserProfile.objects.create(
        user=inactive_user, company=rice_stock.company, role="owner", is_active=False
    )
    response = client.post(
        login_url, {"username": inactive_user.username, "password": "secret"}
    )
    assert response.status_code == 200
    assert not response.wsgi_request.user.is_authenticated

    inactive_company = User.objects.create_user(username="inactive-company", password="secret")
    inactive = type(rice_stock.company).objects.create(
        company_name="Inactive Co", owner_name="Owner", mobile="9876543000",
        subscription_start=timezone.localdate(),
        subscription_end=timezone.localdate() + timedelta(days=14),
        is_active=False,
    )
    UserProfile.objects.create(user=inactive_company, company=inactive, role="owner")
    assert client.post(
        login_url, {"username": inactive_company.username, "password": "secret"}
    ).status_code == 200

    active_user = sign_in(client, rice_stock.company)
    assert client.get(login_url).url == reverse("dashboard")
    client.logout()
    assert client.get(reverse("logout")).url == login_url
    assert not client.session.get("_auth_user_id")
    assert inactive_profile.is_active is False
    assert active_user.is_authenticated is True


@pytest.mark.django_db
def test_legacy_core_login_and_logout_call_through_all_branches(
    rice_stock, monkeypatch
):
    from django.contrib.auth.models import AnonymousUser

    import core.views as legacy_views
    from core.view.auth import logout_view as auth_logout

    factory = RequestFactory()

    def request(method="get", data=None, user=None):
        created = getattr(factory, method)("/login/", data or {})
        created.user = user or AnonymousUser()
        created.session = {}
        created._messages = FallbackStorage(created)
        return created

    assert legacy_views.login_view(request()).status_code == 200
    logged_in = User.objects.create_user(username="legacy-authenticated")
    assert legacy_views.login_view(request(user=logged_in)).url == reverse("dashboard")

    monkeypatch.setattr(legacy_views, "authenticate", lambda *_args, **_kwargs: None)
    assert legacy_views.login_view(request("post", {"username": "x", "password": "x"})).status_code == 200

    no_profile = User.objects.create_user(username="legacy-no-profile")
    monkeypatch.setattr(legacy_views, "authenticate", lambda *_args, **_kwargs: no_profile)
    assert legacy_views.login_view(request("post", {"username": "x", "password": "x"})).status_code == 200

    disabled = User.objects.create_user(username="legacy-disabled")
    UserProfile.objects.create(user=disabled, company=rice_stock.company, role="owner", is_active=False)
    monkeypatch.setattr(legacy_views, "authenticate", lambda *_args, **_kwargs: disabled)
    assert legacy_views.login_view(request("post", {"username": "x", "password": "x"})).status_code == 200

    inactive_company = type(rice_stock.company).objects.create(
        company_name="Legacy Inactive", owner_name="Owner", mobile="9876543100",
        subscription_start=timezone.localdate(),
        subscription_end=timezone.localdate() + timedelta(days=14),
        is_active=False,
    )
    company_user = User.objects.create_user(username="legacy-inactive-company")
    UserProfile.objects.create(user=company_user, company=inactive_company, role="owner")
    monkeypatch.setattr(legacy_views, "authenticate", lambda *_args, **_kwargs: company_user)
    assert legacy_views.login_view(request("post", {"username": "x", "password": "x"})).status_code == 200

    welcome_user = User.objects.create_user(username="legacy-welcome", first_name="")
    UserProfile.objects.create(user=welcome_user, company=rice_stock.company, role="owner")
    monkeypatch.setattr(legacy_views, "authenticate", lambda *_args, **_kwargs: welcome_user)
    mocked_login = Mock()
    monkeypatch.setattr(legacy_views, "login", mocked_login)
    success = legacy_views.login_view(request("post", {"username": "x", "password": "x"}))
    assert success.url == reverse("dashboard")
    mocked_login.assert_called_once()

    monkeypatch.setattr(legacy_views, "logout", Mock())
    assert legacy_views.logout_view(request()).url == reverse("login")
    monkeypatch.setattr(auth_logout, "logout", Mock())
    assert auth_logout.logout_view(request()).url == reverse("login")


@pytest.mark.django_db
def test_legacy_amount_words_formats_rupee_values():
    from core.views import _amount_words

    assert _amount_words(Decimal("1250.99")) == "One Thousand, Two Hundred And Fifty Only"


@pytest.mark.django_db
def test_customer_list_forms_deactivation_and_ledger(client, rice_stock):
    sign_in(client, rice_stock.company)
    buyer = make_customer(rice_stock.company, "Buyer One")
    make_customer(rice_stock.company, "Other Buyer")
    assert len(client.get(reverse("customer_list")).context["customers"]) == 2
    filtered = client.get(reverse("customer_list"), {"q": "Buyer One"})
    assert [row.customer_name for row in filtered.context["customers"]] == ["Buyer One"]

    add = client.get(reverse("add_customer"), {"next": "sale"})
    assert add.context["next"] == "sale"
    form_data = {
        "customer_name": "New Buyer", "mobile": "", "email": "", "gst_number": "",
        "billing_address": "", "shipping_address": "", "city": "", "state": "",
        "country": "India", "pincode": "", "opening_balance": "0",
        "default_cash_discount_percent": "0",
    }
    invalid = client.post(reverse("add_customer"), {**form_data, "customer_name": ""})
    assert invalid.status_code == 200
    created_response = client.post(
        reverse("add_customer"), {**form_data, "next": "sale"}
    )
    created = Customer.objects.get(customer_name="New Buyer")
    assert created_response.url == f"{reverse('add_sale')}?customer={created.pk}"
    normal_response = client.post(
        reverse("add_customer"), {**form_data, "customer_name": "Another Buyer"}
    )
    another = Customer.objects.get(customer_name="Another Buyer")
    assert normal_response.url == reverse("customer_ledger", args=[another.pk])

    edit_get = client.get(reverse("edit_customer", args=[buyer.pk]))
    assert edit_get.context["mode"] == "edit"
    assert client.post(
        reverse("edit_customer", args=[buyer.pk]),
        {**form_data, "customer_name": ""},
    ).status_code == 200
    client.post(reverse("edit_customer", args=[buyer.pk]), {**form_data, "customer_name": "Edited Buyer"})
    buyer.refresh_from_db()
    assert buyer.customer_name == "Edited Buyer"
    assert client.get(reverse("delete_customer", args=[buyer.pk])).status_code == 200
    client.post(reverse("delete_customer", args=[buyer.pk]))
    buyer.refresh_from_db()
    assert buyer.is_active is False
    assert not client.get(reverse("customer_list"), {"q": "Edited Buyer"}).context["customers"]

    sale = make_sale_with_stock(rice_stock, created, invoice="CUSTOMER-LEDGER")
    ledger = client.get(reverse("customer_ledger", args=[created.pk]))
    assert ledger.status_code == 200
    assert ledger.context["customer"] == created
    assert ledger.context["overdue_count"] == 1
    assert sale.pk == ledger.context["rows"][0]["sale"].pk
    assert ledger.context["profit_total"] > 0


@pytest.mark.django_db
def test_mill_add_edit_delete_restore_and_filtered_list(client, rice_stock):
    sign_in(client, rice_stock.company)
    mill_list_url = reverse("mill_list")
    default_list = client.get(mill_list_url)
    assert default_list.context["total_count"] == 1
    response = client.get(mill_list_url, {"q": "Test Rice", "sort": "-balance"})
    assert response.status_code == 200
    assert response.context["total_count"] == 1
    assert response.context["filtered"] is True
    assert response.context["mills"][0].balance == Decimal("52500.00")
    assert client.get(mill_list_url, {"status": "inactive", "balance": "settled"}).context[
        "total_count"
    ] == 0
    assert client.get(mill_list_url, {"balance": "owe", "sort": "purchased"}).context[
        "total_count"
    ] == 1
    advance = Mill.objects.create(
        company=rice_stock.company, mill_name="Advance Mill", mobile="9876543220",
        opening_balance=Decimal("-5"),
    )
    assert client.get(mill_list_url, {"balance": "advance", "sort": "old"}).context[
        "mills"
    ][0].pk == advance.pk
    assert client.get(mill_list_url, {"sort": "not-a-sort"}).context["sort"] == "not-a-sort"

    form_data = {
        "mill_name": "New Mill", "owner_name": "Owner", "mobile": "9876543213",
        "gst_number": "", "address": "", "city": "Patna", "state": "Bihar",
        "opening_balance": "25", "notes": "",
    }
    assert client.get(reverse("add_mill")).context["mode"] == "add"
    assert client.post(
        reverse("add_mill"), {**form_data, "mobile": "123"}
    ).status_code == 200
    saved_mill = client.post(reverse("add_mill"), {**form_data, "save_and_new": "on"})
    assert saved_mill.url == reverse("add_mill")
    report_mill = client.post(
        reverse("add_mill"), {**form_data, "mill_name": "Report Mill"}
    )
    report_supplier = Mill.objects.get(mill_name="Report Mill")
    assert report_mill.url == reverse("mill_report_detail", args=[report_supplier.pk])
    new_mill = Mill.objects.get(mill_name="New Mill")
    assert new_mill.company == rice_stock.company
    edit_url = reverse("edit_mill", args=[new_mill.pk])
    assert client.get(edit_url).context["mode"] == "edit"
    assert client.post(edit_url, {**form_data, "mill_name": ""}).status_code == 200
    client.post(edit_url, {**form_data, "mill_name": "Renamed Mill"})
    new_mill.refresh_from_db()
    assert new_mill.mill_name == "Renamed Mill"

    delete_url = reverse("delete_mill", args=[rice_stock.mill.pk])
    blocked = client.post(delete_url, {"action": "delete"})
    assert blocked.url == delete_url
    assert Mill.objects.filter(pk=rice_stock.mill.pk).exists()
    client.post(delete_url, {"action": "deactivate"})
    rice_stock.mill.refresh_from_db()
    assert not rice_stock.mill.is_active
    client.post(reverse("restore_mill", args=[rice_stock.mill.pk]))
    rice_stock.mill.refresh_from_db()
    assert rice_stock.mill.is_active
    assert client.get(reverse("restore_mill", args=[rice_stock.mill.pk])).status_code == 302

    fresh = Mill.objects.create(
        company=rice_stock.company, mill_name="Mistake Mill", mobile="9876543214"
    )
    client.get(reverse("delete_mill", args=[fresh.pk]))
    deleted = client.post(reverse("delete_mill", args=[fresh.pk]), {"action": "delete"})
    assert deleted.url == mill_list_url
    assert not Mill.objects.filter(pk=fresh.pk).exists()


@pytest.mark.django_db
def test_broker_views_cover_listing_edits_history_toggles_and_receipts(
    client, rice_stock
):
    sign_in(client, rice_stock.company)
    broker = Broker.objects.create(
        company=rice_stock.company,
        broker_name="Broker One",
        city="Patna",
        commission_type=Broker.PER_BAG,
        commission_rate=Decimal("3"),
    )
    inactive = Broker.objects.create(
        company=rice_stock.company, broker_name="Inactive Broker", is_active=False
    )
    all_brokers = client.get(reverse("broker_list"), {"show": "all", "q": "Broker"})
    assert {row.pk for row in all_brokers.context["brokers"]} == {broker.pk, inactive.pk}
    inactive_rows = client.get(reverse("broker_list"), {"show": "inactive"})
    assert [row.pk for row in inactive_rows.context["brokers"]] == [inactive.pk]

    form_data = {
        "broker_name": "New Broker", "mobile": "9876543201", "city": "Patna",
        "address": "", "gst_number": "", "commission_type": Broker.PER_KG,
        "commission_rate": "1.25", "default_cash_discount_percent": "0",
        "opening_balance": "0", "notes": "",
    }
    assert client.get(reverse("add_broker")).context["mode"] == "add"
    assert client.post(reverse("add_broker"), {**form_data, "commission_rate": "-1"}).status_code == 200
    saved_response = client.post(reverse("add_broker"), form_data)
    added = Broker.objects.get(broker_name="New Broker")
    assert saved_response.url == reverse("broker_report_detail", args=[added.pk])

    edit_url = reverse("edit_broker", args=[broker.pk])
    assert client.get(edit_url).context["mode"] == "edit"
    client.post(edit_url, {**form_data, "broker_name": "Broker One Updated"})
    broker.refresh_from_db()
    assert broker.broker_name == "Broker One Updated"

    client.post(reverse("toggle_broker", args=[broker.pk]))
    broker.refresh_from_db()
    assert broker.is_active is False
    client.post(reverse("toggle_broker", args=[broker.pk]))
    broker.refresh_from_db()
    assert broker.is_active is True
    assert client.get(reverse("toggle_broker", args=[broker.pk])).status_code == 302

    customer = make_customer(rice_stock.company)
    sale = make_sale_with_stock(rice_stock, customer, broker=broker, invoice="BROKER-001")
    sale.collect_from = Sale.COLLECT_FROM_BROKER
    sale.save(update_fields=["collect_from"])
    broker_page = client.get(reverse("broker_report_detail", args=[broker.pk]))
    assert broker_page.status_code == 200
    default_brokers = client.get(reverse("broker_list"))
    assert {row.pk for row in default_brokers.context["brokers"]} == {
        broker.pk,
        added.pk,
    }
    assert broker_page.context["sales"][0].pk == sale.pk
    assert broker_page.context["profit_known"] == 1
    broker_settlement = client.get(reverse("settle_sale", args=[sale.pk]))
    assert broker_settlement.context["form"].initial["cash_discount_percent"] == broker.default_cash_discount_percent

    commission_url = reverse("add_broker_payment", args=[broker.pk])
    assert client.get(commission_url).context["kind"] == "broker"
    invalid = client.post(commission_url, receipt_data("-1"))
    assert invalid.status_code == 200
    client.post(commission_url, receipt_data("5"))
    commission_payment = Payment.objects.get(related_type="broker", broker=broker)
    assert commission_payment.amount == Decimal("5.00")

    receipt_url = reverse("add_broker_receipt", args=[broker.pk])
    assert client.get(receipt_url).context["kind"] == "broker_receipt"
    client.post(receipt_url, receipt_data("100"))
    receipt = Payment.objects.get(related_type="sale", broker=broker)
    assert receipt.amount == Decimal("100.00")
    assert receipt.sale is None


@pytest.mark.django_db
def test_mill_and_purchase_payment_views_validate_and_save_account_payments(
    client, rice_stock
):
    sign_in(client, rice_stock.company)
    mill_url = reverse("add_mill_payment", args=[rice_stock.mill.pk])
    assert client.get(mill_url).context["purchase"] is None
    invalid = client.post(mill_url, {"amount": "abc", "payment_mode": "", "payment_date": "bad"})
    assert invalid.status_code == 200
    assert "amount" in invalid.context["errors"]
    assert "payment_mode" in invalid.context["errors"]
    assert "payment_date" in invalid.context["errors"]
    zero_amount = client.post(mill_url, {
        "amount": "0", "payment_mode": "Cash",
        "payment_date": timezone.localdate().isoformat(),
    })
    assert "amount" in zero_amount.context["errors"]
    bill_url = reverse("add_purchase_payment", args=[rice_stock.purchase.pk])
    bill_page = client.get(bill_url)
    assert bill_page.context["purchase"] == rice_stock.purchase
    assert bill_page.context["due"] > 0

    paid = client.post(mill_url, {
        "amount": "60000", "payment_mode": "Bank transfer",
        "payment_date": timezone.localdate().isoformat(), "notes": " " + "n" * 550,
    })
    assert paid.url == reverse("mill_report_detail", args=[rice_stock.mill.pk])
    mill_payment = Payment.objects.get(mill=rice_stock.mill, purchase__isnull=True)
    assert mill_payment.amount == Decimal("60000")
    assert len(mill_payment.notes) == 500

    mill_payment.delete()
    future = client.post(bill_url, {
        "amount": "1", "payment_mode": "Cash",
        "payment_date": (timezone.localdate() + timedelta(days=1)).isoformat(),
    })
    assert "payment_date" in future.context["errors"]
    response = client.post(bill_url, {
        "amount": "1000", "payment_mode": "UPI",
        "payment_date": timezone.localdate().isoformat(),
    })
    assert response.url == reverse("purchase_detail", args=[rice_stock.purchase.pk])
    assert Payment.objects.filter(purchase=rice_stock.purchase, amount=1000).exists()
    normal_mill_payment = client.post(mill_url, {
        "amount": "10", "payment_mode": "Cash",
        "payment_date": timezone.localdate().isoformat(),
    })
    assert normal_mill_payment.url == reverse("mill_report_detail", args=[rice_stock.mill.pk])
    overpaid_bill = client.post(bill_url, {
        "amount": "60000", "payment_mode": "Cash",
        "payment_date": timezone.localdate().isoformat(),
    })
    assert overpaid_bill.url == reverse("purchase_detail", args=[rice_stock.purchase.pk])


@pytest.mark.django_db
def test_purchase_add_edit_and_scan_prefill_save_database_breakdown(client, rice_stock):
    sign_in(client, rice_stock.company)
    add_url = reverse("add_purchase")
    page = client.get(add_url)
    assert page.status_code == 200
    assert str(rice_stock.product.pk) in page.context["product_tax_json"]
    assert str(rice_stock.mill.pk) in page.context["next_bill_numbers"]

    created_response = client.post(add_url, purchase_post_data(rice_stock, paid="500"))
    purchase = Purchase.objects.get(invoice_no="NEW-BILL")
    assert created_response.url == reverse("purchase_detail", args=[purchase.pk])
    assert purchase.total_bags == 2
    assert purchase.freight_charge == Decimal("100")
    assert purchase.labour_charge == 0
    assert purchase.expenses.get(category=PurchaseExpense.OTHER).amount == Decimal("10")
    assert purchase.expenses.get(category=PurchaseExpense.LABOUR).amount == Decimal("25")
    assert Payment.objects.filter(purchase=purchase, amount=500).exists()

    edit_url = reverse("edit_purchase", args=[purchase.pk])
    edit_page = client.get(edit_url)
    assert edit_page.context["mode"] == "edit"
    edited_data = purchase_post_data(rice_stock, invoice="")
    edited_data.update({
        "purchaseitem_set-INITIAL_FORMS": "1",
        "purchaseitem_set-0-id": str(purchase.purchaseitem_set.get().pk),
        "purchaseitem_set-0-bag_count": "3",
        "amount_paid_now": "0",
    })
    edit_response = client.post(edit_url, edited_data)
    purchase.refresh_from_db()
    assert edit_response.url == reverse("purchase_detail", args=[purchase.pk])
    assert purchase.total_bags == 3

    from core.view.purchase.scan import SESSION_KEY

    scan_draft = {
        "bill_file": "", "source": "qr", "irn": "IRN-TEST",
        "warnings": [], "lines": [],
    }
    session = client.session
    session[SESSION_KEY] = scan_draft
    session.save()
    scanned_data = purchase_post_data(rice_stock, invoice="SCANNED-POST")
    scanned_data.update({
        "locked_mill": str(rice_stock.mill.pk),
        "scan": "1",
        "save_and_new": "on",
        "transport_by_mill": "",
        "labour_by_mill": "on",
    })
    scanned_response = client.post(
        f"{add_url}?mill={rice_stock.mill.pk}", scanned_data
    )
    scanned_purchase = Purchase.objects.get(invoice_no="SCANNED-POST")
    assert scanned_response.url == f"{add_url}?mill={rice_stock.mill.pk}"
    assert scanned_purchase.entry_source == "qr"
    assert scanned_purchase.irn == "IRN-TEST"
    assert scanned_purchase.freight_charge == 0
    assert scanned_purchase.labour_charge == Decimal("25")
    assert not PurchaseExpense.objects.filter(
        purchase=scanned_purchase, category=PurchaseExpense.LABOUR
    ).exists()
    assert SESSION_KEY not in client.session
    supplier_data = purchase_post_data(rice_stock, invoice="SUPPLIER-REDIRECT")
    supplier_data["locked_mill"] = str(rice_stock.mill.pk)
    supplier_redirect = client.post(
        f"{add_url}?mill={rice_stock.mill.pk}", supplier_data
    )
    supplier_purchase = Purchase.objects.get(invoice_no="SUPPLIER-REDIRECT")
    assert supplier_redirect.url == reverse(
        "mill_report_detail", args=[rice_stock.mill.pk]
    )
    assert supplier_purchase.mill == rice_stock.mill

    automatic_data = purchase_post_data(rice_stock, invoice="")
    automatic_data["save_and_new"] = "on"
    automatic_data["transport_amount"] = "0"
    automatic_data["labour_amount"] = "0"
    automatic_data["expense_other"] = "0"
    automatic_data["purchaseitem_set-TOTAL_FORMS"] = "3"
    for form_index in (0, 1):
        for field in ("product", "bag_weight", "bag_count", "purchase_price", "gst_percent"):
            automatic_data[f"purchaseitem_set-{form_index}-{field}"] = ""
    automatic_data["purchaseitem_set-0-DELETE"] = "on"
    automatic_data.update({
        "purchaseitem_set-2-product": str(rice_stock.product.pk),
        "purchaseitem_set-2-bag_weight": "50",
        "purchaseitem_set-2-bag_count": "1",
        "purchaseitem_set-2-purchase_price": "100",
        "purchaseitem_set-2-gst_percent": "5",
    })
    auto_response = client.post(add_url, automatic_data)
    auto_purchase = Purchase.objects.exclude(invoice_no="MILL-001").order_by("-pk").first()
    assert auto_response.url == add_url
    assert auto_purchase.invoice_no
    assert auto_purchase.purchaseitem_set.count() == 1
    assert not auto_purchase.expenses.exists()

    draft = {
        "mill_id": rice_stock.mill.pk,
        "bill_number": "SCANNED-001",
        "bill_date": timezone.localdate().isoformat(),
        "tax_type": Purchase.NO_TAX,
        "lines": [
            {"product_id": rice_stock.product.pk, "bag_weight": 25, "bag_count": 4,
             "rate": "90", "gst_percent": ""},
            {"product_id": -1, "bag_count": 1, "rate": "10"},
        ],
    }
    session = client.session
    session[SESSION_KEY] = draft
    session.save()
    scan_page = client.get(add_url, {"scan": "1"})
    assert scan_page.context["scan"] == draft
    assert not scan_page.context["form"].fields["mill"].widget.is_hidden
    assert len(scan_page.context["formset"].forms) == 2
    locked = client.get(add_url, {"mill": str(rice_stock.mill.pk)})
    assert locked.context["form"].fields["mill"].widget.is_hidden


@pytest.mark.django_db
def test_purchase_lists_detail_expense_and_delete_paths(client, rice_stock):
    sign_in(client, rice_stock.company)
    rice_stock.lot.compute()
    rice_stock.lot.save()
    list_url = reverse("purchase_list")
    listed = client.get(list_url, {"q": "MILL", "status": "due", "mill": str(rice_stock.mill.pk)})
    assert listed.status_code == 200
    assert listed.context["count"] == 1
    assert listed.context["total_due"] == rice_stock.purchase.total_amount
    assert client.get(list_url, {"status": "paid"}).context["count"] == 0
    partial_payment = Payment.objects.create(
        company=rice_stock.company, related_type="purchase", mill=rice_stock.mill,
        purchase=rice_stock.purchase, amount=Decimal("100"),
        payment_mode="Cash", payment_date=timezone.localdate(),
    )
    date_filter = client.get(list_url, {
        "from": (timezone.localdate() - timedelta(days=2)).isoformat(),
        "to": timezone.localdate().isoformat(),
        "status": "partial",
    })
    assert date_filter.context["count"] == 1
    partial_payment.delete()

    detail_url = reverse("purchase_detail", args=[rice_stock.purchase.pk])
    detail = client.get(detail_url, {"margin": "10"})
    assert detail.status_code == 200
    assert detail.context["purchase"] == rice_stock.purchase
    assert detail.context["costing"]["suggested_per_kg"] > 0
    assert client.get(detail_url, {"margin": "not-a-number"}).status_code == 200

    expense_url = reverse("add_purchase_expense", args=[rice_stock.purchase.pk])
    client.post(expense_url, {"amount": "not-money"})
    client.post(expense_url, {"amount": "-2"})
    assert not rice_stock.purchase.expenses.exists()
    client.post(expense_url, {
        "amount": "75", "category": PurchaseExpense.OTHER, "paid_to": "Supplier",
        "payment_mode": "Cash", "expense_date": "", "notes": "Packing",
    })
    expense = rice_stock.purchase.expenses.get()
    assert expense.amount == Decimal("75")
    assert expense.paid_to == "Supplier"

    delete_expense_url = reverse(
        "delete_purchase_expense", args=[rice_stock.purchase.pk, expense.pk]
    )
    assert client.get(reverse("delete_purchase", args=[rice_stock.purchase.pk])).context[
        "can_delete"
    ]
    client.post(delete_expense_url)
    assert not PurchaseExpense.objects.filter(pk=expense.pk).exists()

    protected_payment = Payment.objects.create(
        company=rice_stock.company, related_type="purchase", mill=rice_stock.mill,
        purchase=rice_stock.purchase, amount=Decimal("100"),
        payment_mode="Cash", payment_date=timezone.localdate(),
    )
    blocked = client.post(reverse("delete_purchase", args=[rice_stock.purchase.pk]))
    assert blocked.url == detail_url
    assert Purchase.objects.filter(pk=rice_stock.purchase.pk).exists()
    protected_payment.delete()
    deleted = client.post(reverse("delete_purchase", args=[rice_stock.purchase.pk]))
    assert deleted.url == list_url
    assert not Purchase.objects.filter(pk=rice_stock.purchase.pk).exists()


@pytest.mark.django_db
def test_scan_upload_qr_supplier_discard_and_bill_file(client, rice_stock, monkeypatch):
    sign_in(client, rice_stock.company)
    from core.services.bill_scan import BillScanError
    from core.view.purchase import scan

    scan_url = reverse("scan_purchase_bill")
    monkeypatch.setattr(scan, "ai_enabled", lambda: False)
    assert client.get(scan_url).context["ai_enabled"] is False
    empty = client.post(scan_url, {})
    assert "Scan the QR code" in empty.context["error"]

    monkeypatch.setattr(scan, "parse_qr", lambda _text: {"kind": "other"})
    unsupported_qr = client.post(scan_url, {"qr_text": "not useful"})
    assert "not a GST e-invoice" in unsupported_qr.context["error"]

    bad_upload = SimpleUploadedFile("bill.txt", b"nope", content_type="text/plain")
    unsupported_upload = client.post(scan_url, {"bill": bad_upload})
    assert "Upload a photo" in unsupported_upload.context["error"]

    saved_paths = []
    monkeypatch.setattr(scan.default_storage, "save", lambda path, _content: saved_paths.append(path) or path)
    monkeypatch.setattr(scan.default_storage, "delete", Mock())
    monkeypatch.setattr(scan, "ai_enabled", lambda: True)
    ai_reader = Mock(return_value={"invoice_no": "AI-1"})
    monkeypatch.setattr(scan, "read_bill_with_ai", ai_reader)
    monkeypatch.setattr(
        scan, "build_draft",
        lambda _company, **kwargs: {
            "supplier": {"name": "AI Mill"}, "lines": [], "bill_file": kwargs["bill_file"],
            "source": "ai", "warnings": [],
        },
    )
    image = SimpleUploadedFile("bill.heic", b"image", content_type="image/heic")
    accepted = client.post(scan_url, {"bill": image})
    assert accepted.url == f"{reverse('add_purchase')}?scan=1"
    assert saved_paths and client.session[scan.SESSION_KEY]["source"] == "ai"
    assert ai_reader.call_args.args[1] == "image/jpeg"

    add_supplier_url = reverse("scan_add_supplier")
    no_draft_session = client.session
    no_draft_session.pop(scan.SESSION_KEY, None)
    no_draft_session.save()
    assert client.post(add_supplier_url, {}).url == scan_url

    session = client.session
    session[scan.SESSION_KEY] = {
        "supplier": {"name": "Scanned Mill", "mobile": "9876543202", "gstin": ""},
        "lines": [],
    }
    session.save()
    added_response = client.post(add_supplier_url, {})
    mill = Mill.objects.get(mill_name="Scanned Mill")
    assert added_response.url == f"{reverse('add_purchase')}?scan=1"
    assert client.session[scan.SESSION_KEY]["mill_id"] == mill.pk
    assert client.post(add_supplier_url, {"mill_name": rice_stock.mill.mill_name}).status_code == 302

    session = client.session
    session[scan.SESSION_KEY] = {"bill_file": "purchase_bills/pending/old.pdf"}
    session.save()
    storage_delete = Mock(side_effect=OSError("storage unavailable"))
    monkeypatch.setattr(scan.default_storage, "delete", storage_delete)
    discarded = client.get(reverse("discard_scan"))
    assert discarded.url == reverse("add_purchase")
    assert scan.SESSION_KEY not in client.session
    storage_delete.assert_called_once_with("purchase_bills/pending/old.pdf")
    monkeypatch.setattr(scan.default_storage, "delete", Mock())

    missing_file = client.get(reverse("purchase_bill_file", args=[rice_stock.purchase.pk]))
    assert missing_file.status_code == 404

    monkeypatch.setattr(scan, "ai_enabled", lambda: False)
    monkeypatch.setattr(
        scan, "build_draft", lambda *_args, **_kwargs: pytest.fail("AI disabled")
    )
    disabled_image = SimpleUploadedFile(
        "photo.png", b"image", content_type="image/png"
    )
    disabled = client.post(scan_url, {"bill": disabled_image})
    assert "Reading bill photos is not switched on" in disabled.context["error"]

    # A missing but otherwise acceptable image gives a useful, non-500 error.
    monkeypatch.setattr(scan, "ai_enabled", lambda: False)
    monkeypatch.setattr(scan, "parse_qr", lambda _text: {"kind": "einvoice"})
    monkeypatch.setattr(
        scan, "build_draft",
        lambda _company, **_kwargs: {"lines": [], "warnings": [], "bill_file": ""},
    )
    einvoice = client.post(scan_url, {"qr_text": "valid QR"})
    assert einvoice.url == f"{reverse('add_purchase')}?scan=1"

    # Failed AI reads remove the pending upload rather than leaving an orphan.
    monkeypatch.setattr(scan, "ai_enabled", lambda: True)
    monkeypatch.setattr(scan, "read_bill_with_ai", Mock(side_effect=BillScanError("AI unavailable")))
    failed_image = SimpleUploadedFile("bad.jpg", b"image", content_type="image/jpeg")
    failed = client.post(scan_url, {"bill": failed_image})
    assert "AI unavailable" in failed.context["error"]
    warning_image = SimpleUploadedFile("warning.jpg", b"image", content_type="image/jpeg")
    warning_result = client.post(
        scan_url, {"qr_text": "invoice qr", "bill": warning_image}
    )
    assert warning_result.url == f"{reverse('add_purchase')}?scan=1"
    assert client.session[scan.SESSION_KEY]["warnings"][0] == "AI unavailable"

    from core.view.purchase.scan import attach_scan

    attachment = rice_stock.purchase.bill_file
    saved_file = Mock()
    monkeypatch.setattr(attachment, "save", saved_file)
    monkeypatch.setattr(scan.default_storage, "exists", lambda _path: True)
    monkeypatch.setattr(scan.default_storage, "open", lambda *_args: BytesIO(b"original"))
    attach_scan(rice_stock.purchase, {
        "bill_file": "purchase_bills/pending/scan-original.pdf",
        "source": "qr+ai",
        "irn": "X" * 100,
    })
    assert rice_stock.purchase.entry_source == "qr+ai"
    assert rice_stock.purchase.irn == "X" * 80
    saved_file.assert_called_once()
    scan.default_storage.delete.assert_called()

    from django.db.models.fields.files import FieldFile

    Purchase.objects.filter(pk=rice_stock.purchase.pk).update(
        bill_file="purchase_bills/missing.pdf"
    )
    missing_storage_file = Mock(side_effect=FileNotFoundError)
    monkeypatch.setattr(FieldFile, "open", missing_storage_file)
    assert client.get(
        reverse("purchase_bill_file", args=[rice_stock.purchase.pk])
    ).status_code == 404
    monkeypatch.setattr(
        FieldFile, "open", lambda _self, _mode="rb": BytesIO(b"bill")
    )
    delivered = client.get(reverse("purchase_bill_file", args=[rice_stock.purchase.pk]))
    assert delivered.status_code == 200
    assert delivered["Content-Type"] == "application/pdf"


@pytest.mark.django_db
def test_party_statement_exports_and_trade_register_filters_download(client, rice_stock, monkeypatch):
    sign_in(client, rice_stock.company)
    customer = make_customer(rice_stock.company)
    broker = Broker.objects.create(company=rice_stock.company, broker_name="Register Broker")
    sale = make_sale_with_stock(rice_stock, customer, broker=broker, invoice="REGISTER-1")

    customer_export = Mock(return_value=HttpResponse(b"customer report"))
    broker_export = Mock(return_value=HttpResponse(b"broker report"))
    monkeypatch.setattr("core.view.reports.party_statements.report_excel", customer_export)
    monkeypatch.setattr("core.view.reports.party_statements.report_pdf", broker_export)
    customer_response = client.get(
        reverse("customer_statement_export", args=[customer.pk, "xlsx"]),
        {"from": "2026-01-01", "to": "2026-12-31", "internal": "1"},
    )
    assert customer_response.content == b"customer report"
    assert client.get(
        reverse("broker_statement_export", args=[broker.pk, "pdf"]),
        {"month": "2026-12", "internal": "1"},
    ).content == b"broker report"
    assert customer_export.call_args.kwargs["internal"] is True
    assert broker_export.call_args.kwargs["internal"] is True
    client.get(
        reverse("customer_statement_export", args=[customer.pk, "pdf"]),
        {"from": "not-a-date"},
    )
    assert broker_export.call_args.kwargs["internal"] is False

    register_url = reverse("trade_register")
    page = client.get(register_url, {
        "from": (timezone.localdate() + timedelta(days=2)).isoformat(),
        "to": (timezone.localdate() - timedelta(days=2)).isoformat(),
        "customer": str(customer.pk), "broker": str(broker.pk),
        "mill": str(rice_stock.mill.pk), "status": "on_the_way",
    })
    assert page.status_code == 200
    assert page.context["date_from"] <= page.context["date_to"]
    assert page.context["filtered"] is True
    assert [row["sale"].pk for row in page.context["rows"]] == [sale.pk]
    invalid_dates = client.get(register_url, {"from": "bad-date", "to": "also-bad"})
    assert invalid_dates.status_code == 200
    export = Mock(return_value=HttpResponse(b"register"))
    monkeypatch.setattr("core.view.reports.trade_register.register_excel", export)
    exported = client.get(register_url, {"export": "xlsx", "status": "unknown"})
    assert exported.content == b"register"
    assert export.call_args.args[1][0]["sale"].pk == sale.pk


@pytest.mark.django_db
def test_sale_entry_edit_list_details_print_and_settlement(client, rice_stock):
    sign_in(client, rice_stock.company)
    customer = make_customer(rice_stock.company)
    add_url = reverse("add_sale")

    initial = client.get(add_url, {"customer": str(customer.pk)})
    assert initial.context["mode"] == "add"
    assert initial.context["form"].initial["customer"] == customer.pk
    assert initial.context["has_stock"] is True
    no_selection = client.get(add_url, {"customer": "not-an-id"})
    assert "customer" not in no_selection.context["form"].initial

    invalid = client.post(add_url, sale_post_data(rice_stock, customer, bag_count=""))
    assert invalid.status_code == 200
    no_stock = client.post(add_url, sale_post_data(rice_stock, customer, bag_count="20"))
    assert no_stock.status_code == 200
    assert no_stock.context["stock_errors"]
    assert not Sale.objects.exists()

    posted = sale_post_data(rice_stock, customer, bag_count="2")
    posted["save_and_new"] = "on"
    saved = client.post(add_url, posted)
    sale = Sale.objects.get(customer=customer)
    assert saved.url == add_url
    assert sale.total_bags == 2
    assert sale.customer_name == customer.customer_name
    assert sale.items.count() == 1
    assert sale.lots.get().bag_count == 2

    standalone = client.post(add_url, sale_post_data(rice_stock, customer, bag_count="1"))
    second_sale = Sale.objects.exclude(pk=sale.pk).get()
    assert standalone.url == reverse("sale_detail", args=[second_sale.pk])
    second_sale.delete()

    detail_url = reverse("sale_detail", args=[sale.pk])
    detail = client.get(detail_url)
    assert detail.status_code == 200
    assert detail.context["items"][0].product == rice_stock.product
    assert detail.context["profit"]["profit"] is not None
    assert detail.context["share_text"].startswith("Invoice ")

    settle_url = reverse("settle_sale", args=[sale.pk])
    settle_get = client.get(settle_url)
    assert settle_get.context["form"].initial["received_weight_kg"] == sale.total_quantity_kg
    print_page = client.get(reverse("sale_print", args=[sale.pk]))
    assert print_page.context["statement_url"] == ""
    sale.unload_date = timezone.localdate()
    sale.save(update_fields=["unload_date"])
    assert client.get(reverse("sale_print", args=[sale.pk])).context["statement_url"]

    edit_url = reverse("edit_sale", args=[sale.pk])
    assert client.get(edit_url).context["mode"] == "edit"
    edited_data = sale_post_data(rice_stock, customer, bag_count="3")
    edited_data.update({
        "items-INITIAL_FORMS": "1",
        "items-0-id": str(sale.items.get().pk),
    })
    updated = client.post(edit_url, edited_data)
    sale.refresh_from_db()
    assert updated.url == detail_url
    assert sale.total_bags == 3
    excessive_edit = {
        **edited_data,
        "items-0-id": str(sale.items.get().pk),
        "items-0-bag_count": "20",
    }
    rejected_edit = client.post(edit_url, excessive_edit)
    assert rejected_edit.status_code == 200
    assert rejected_edit.context["stock_errors"]
    sale.refresh_from_db()
    assert sale.total_bags == 3

    sale.due_date = timezone.localdate() - timedelta(days=1)
    sale.save(update_fields=["due_date"])
    listed = client.get(reverse("sale_list"), {"q": customer.customer_name, "status": "due"})
    assert listed.status_code == 200
    assert listed.context["count"] == 1
    assert listed.context["total_bags"] == 3
    assert client.get(reverse("sale_list"), {"status": "paid"}).context["count"] == 0
    assert client.get(reverse("sale_list"), {"status": "overdue"}).context["count"] == 1
    broker = Broker.objects.create(company=rice_stock.company, broker_name="Filter Broker")
    broker_sale = make_sale(
        rice_stock.company, customer, broker=broker, invoice="FILTERED-SALE"
    )
    date_filtered = client.get(reverse("sale_list"), {
        "customer": str(customer.pk),
        "broker": str(broker.pk),
        "from": (timezone.localdate() - timedelta(days=2)).isoformat(),
        "to": timezone.localdate().isoformat(),
    })
    assert [row.pk for row in date_filtered.context["sales"]] == [broker_sale.pk]
    broker_sale.delete()

    invalid_settlement = client.post(settle_url, {
        "unload_date": timezone.localdate().isoformat(),
        "received_weight_kg": "-1",
        "cash_discount_percent": "0",
    })
    assert invalid_settlement.status_code == 200
    settled = client.post(settle_url, {
        "unload_date": timezone.localdate().isoformat(),
        "received_weight_kg": "145",
        "cash_discount_percent": "0",
        "transport_paid_by_customer": "0",
        "other_deductions": "0",
        "other_deductions_note": "",
    })
    assert settled.url == detail_url
    sale.refresh_from_db()
    assert sale.received_weight_kg == Decimal("145")
    assert sale.unload_date == timezone.localdate()


@pytest.mark.django_db
def test_sale_receipts_payment_redirects_and_deletion_rules(client, rice_stock):
    sign_in(client, rice_stock.company)
    customer = make_customer(rice_stock.company, "Payment Buyer")
    broker = Broker.objects.create(company=rice_stock.company, broker_name="Payment Broker")
    sale = make_sale(rice_stock.company, customer, invoice="PAYMENT-SALE")
    broker_sale = make_sale(
        rice_stock.company, customer, broker=broker, invoice="BROKER-PAYMENT"
    )
    broker_sale.collect_from = Sale.COLLECT_FROM_BROKER
    broker_sale.save(update_fields=["collect_from"])

    sale_payment_url = reverse("add_sale_payment", args=[sale.pk])
    assert client.get(sale_payment_url).context["kind"] == "sale"
    assert client.post(sale_payment_url, receipt_data("bad")).context["kind"] == "sale"
    direct_paid = client.post(sale_payment_url, receipt_data("15000"))
    assert direct_paid.url == reverse("sale_detail", args=[sale.pk])
    direct_payment = Payment.objects.get(sale=sale)
    assert direct_payment.customer == customer
    assert direct_payment.broker is None

    broker_payment_url = reverse("add_sale_payment", args=[broker_sale.pk])
    client.post(broker_payment_url, receipt_data("13000"))
    broker_payment = Payment.objects.get(sale=broker_sale)
    assert broker_payment.broker == broker
    assert broker_payment.customer is None

    partial_customer = make_customer(rice_stock.company, "Partial Buyer")
    partial_sale = make_sale(
        rice_stock.company, partial_customer, invoice="PARTIAL-PAYMENT"
    )
    client.post(
        reverse("add_sale_payment", args=[partial_sale.pk]), receipt_data("100")
    )
    assert client.get(reverse("sale_list"), {"status": "partial"}).context["count"] == 1

    customer_payment_url = reverse("add_customer_payment", args=[customer.pk])
    assert client.get(customer_payment_url).context["kind"] == "customer"
    client.post(customer_payment_url, receipt_data("20000"))
    account_payment = Payment.objects.filter(customer=customer, sale__isnull=True).latest("pk")
    assert account_payment.amount == Decimal("20000")
    second_customer = make_customer(rice_stock.company, "Second Payment Buyer")
    make_sale(rice_stock.company, second_customer, invoice="SECOND-CUSTOMER-SALE")
    client.post(
        reverse("add_customer_payment", args=[second_customer.pk]), receipt_data("1")
    )
    assert Payment.objects.filter(customer=second_customer, sale__isnull=True).exists()

    # GET leaves records intact; POST returns each payment to its ledger page.
    assert client.get(reverse("delete_payment", args=[direct_payment.pk])).url == reverse(
        "sale_detail", args=[sale.pk]
    )
    client.post(reverse("delete_payment", args=[direct_payment.pk]))
    assert not Payment.objects.filter(pk=direct_payment.pk).exists()
    assert client.get(reverse("delete_payment", args=[account_payment.pk])).url == reverse(
        "customer_ledger", args=[customer.pk]
    )
    assert client.get(reverse("delete_payment", args=[broker_payment.pk])).url == reverse(
        "sale_detail", args=[broker_sale.pk]
    )

    broker_only = Payment.objects.create(
        company=rice_stock.company, related_type="sale", broker=broker, amount=1,
        payment_mode="Cash", payment_date=timezone.localdate(),
    )
    assert client.get(reverse("delete_payment", args=[broker_only.pk])).url == reverse(
        "broker_report_detail", args=[broker.pk]
    )
    orphan_receipt = Payment.objects.create(
        company=rice_stock.company, related_type="sale", amount=1,
        payment_mode="Cash", payment_date=timezone.localdate(),
    )
    assert client.get(reverse("delete_payment", args=[orphan_receipt.pk])).url == reverse(
        "sale_list"
    )
    commission = Payment.objects.create(
        company=rice_stock.company, related_type="broker", broker=broker, amount=1,
        payment_mode="Cash", payment_date=timezone.localdate(),
    )
    assert client.get(reverse("delete_payment", args=[commission.pk])).url == reverse(
        "broker_report_detail", args=[broker.pk]
    )
    mill_payment = Payment.objects.create(
        company=rice_stock.company, related_type="purchase", mill=rice_stock.mill,
        amount=1, payment_mode="Cash", payment_date=timezone.localdate(),
    )
    assert client.get(reverse("delete_payment", args=[mill_payment.pk])).url == reverse("dashboard")

    delete_sale_url = reverse("delete_sale", args=[sale.pk])
    client.get(delete_sale_url)
    protected = Payment.objects.create(
        company=rice_stock.company, related_type="sale", sale=sale, customer=customer,
        amount=1, payment_mode="Cash", payment_date=timezone.localdate(),
    )
    assert client.get(delete_sale_url).context["can_delete"] is False
    assert client.post(delete_sale_url).status_code == 200
    protected.delete()
    assert client.post(delete_sale_url).url == reverse("sale_list")
    assert not Sale.objects.filter(pk=sale.pk).exists()
