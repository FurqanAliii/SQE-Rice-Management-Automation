from datetime import timedelta
from decimal import Decimal
import sys
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from django.contrib.auth.models import User
from django.contrib.messages.storage.fallback import FallbackStorage
from django.core.management import call_command
from django.http import HttpResponse
from django.test import RequestFactory, override_settings
from django.urls import reverse
from django.utils import timezone

from billing import admin as billing_admin
from billing import services
from billing.management.commands.seed_plans import PLANS
from billing.middleware import SubscriptionMiddleware
from billing.models import Plan, Subscription, SubscriptionPayment
from core.models import Company, UserProfile


def make_plan(**overrides):
    values = {
        "name": "Trader",
        "code": "trader",
        "price": Decimal("125.50"),
        "duration_days": 30,
        "features": "Sales\nInventory",
    }
    values.update(overrides)
    return Plan.objects.create(**values)


def complete_business_profile(company):
    company.address = "12 Market Road"
    company.city = "Patna"
    company.state = "Bihar"
    company.pincode = "800001"
    company.bank_account_no = "1234567890"
    company.bank_ifsc = "ABCD0123456"
    company.bank_name = "Test Bank"
    company.save()


@pytest.mark.django_db
def test_home_displays_active_plans_and_only_the_current_company_payments(
    client, owner_account, monkeypatch
):
    active_plan = make_plan()
    make_plan(code="inactive", is_active=False)
    for _ in range(21):
        SubscriptionPayment.objects.create(
            company=owner_account.company,
            plan=active_plan,
            amount=active_plan.price,
        )
    other_company = Company.objects.create(
        company_name="Other Rice Traders",
        owner_name="Other Owner",
        email="other@example.com",
        mobile="9876543299",
        subscription_start=timezone.localdate(),
        subscription_end=timezone.localdate() + timedelta(days=14),
    )
    SubscriptionPayment.objects.create(
        company=other_company, plan=active_plan, amount=active_plan.price
    )
    monkeypatch.setattr(services, "razorpay_enabled", lambda: True)
    client.force_login(owner_account.user)

    response = client.get(reverse("billing:home"))

    assert response.status_code == 200
    assert list(response.context["plans"]) == [active_plan]
    payments = list(response.context["payments"])
    assert len(payments) == 20
    assert all(payment.company_id == owner_account.company.id for payment in payments)
    assert response.context["razorpay_enabled"] is True


@pytest.mark.django_db
def test_checkout_requires_complete_invoice_profile_before_creating_payment(
    client, owner_account, monkeypatch
):
    selected_plan = make_plan()
    create_order = Mock()
    monkeypatch.setattr(services, "create_order", create_order)
    client.force_login(owner_account.user)

    response = client.get(reverse("billing:checkout", args=[selected_plan.code]))

    assert response.status_code == 302
    assert response.url == reverse("accounts:business_profile")
    create_order.assert_not_called()


@pytest.mark.django_db
@override_settings(RAZORPAY_KEY_ID="rzp-test")
def test_checkout_renders_payment_context_for_complete_profile(
    client, owner_account, monkeypatch
):
    selected_plan = make_plan()
    complete_business_profile(owner_account.company)
    payment = SubscriptionPayment.objects.create(
        company=owner_account.company,
        plan=selected_plan,
        amount=selected_plan.price,
    )
    create_order = Mock(return_value=(payment, "order-test"))
    monkeypatch.setattr(services, "create_order", create_order)
    monkeypatch.setattr(services, "razorpay_enabled", lambda: False)
    client.force_login(owner_account.user)

    response = client.get(reverse("billing:checkout", args=[selected_plan.code]))

    assert response.status_code == 200
    assert response.context["payment"] == payment
    assert response.context["order_id"] == "order-test"
    assert response.context["razorpay_key"] == "rzp-test"
    assert response.context["razorpay_enabled"] is False
    assert response.context["amount_paise"] == 12550
    create_order.assert_called_once_with(owner_account.company, selected_plan)


@pytest.mark.django_db
def test_checkout_without_a_company_skips_profile_validation(client, monkeypatch):
    selected_plan = make_plan()
    payment = SimpleNamespace(id=12)
    create_order = Mock(return_value=(payment, ""))
    monkeypatch.setattr(services, "create_order", create_order)
    superuser = User.objects.create_superuser(
        username="billing-admin", email="admin@example.com", password="secret"
    )
    client.force_login(superuser)

    response = client.get(reverse("billing:checkout", args=[selected_plan.code]))

    assert response.status_code == 200
    assert response.context["company"] is None
    create_order.assert_called_once_with(None, selected_plan)


@pytest.mark.django_db
def test_payment_success_redirects_on_get_and_reports_confirmation_outcomes(
    client, owner_account, monkeypatch
):
    client.force_login(owner_account.user)
    url = reverse("billing:payment_success")
    confirm_payment = Mock()
    monkeypatch.setattr(services, "confirm_payment", confirm_payment)

    get_response = client.get(url)
    assert get_response.status_code == 302
    assert get_response.url == reverse("billing:home")
    confirm_payment.assert_not_called()

    confirm_payment.side_effect = ValueError("invalid signature")
    failed_response = client.post(
        url,
        {
            "razorpay_order_id": "order-bad",
            "razorpay_payment_id": "pay-bad",
            "razorpay_signature": "bad",
        },
    )
    assert failed_response.status_code == 302
    assert failed_response.url == reverse("billing:home")
    assert "Payment could not be confirmed: invalid signature" in [
        str(message) for message in failed_response.wsgi_request._messages
    ]

    confirm_payment.side_effect = None
    success_response = client.post(url, {})
    assert success_response.status_code == 302
    assert success_response.url == reverse("billing:home")
    confirm_payment.assert_called_with(
        owner_account.company, order_id="", payment_id="", signature=""
    )
    assert "Payment received. Your subscription is active." in [
        str(message) for message in success_response.wsgi_request._messages
    ]


@pytest.mark.django_db
def test_razorpay_webhook_rejects_non_post_and_service_errors_then_accepts(
    client, monkeypatch
):
    url = reverse("billing:razorpay_webhook")
    assert client.get(url).status_code == 400
    handle_webhook = Mock(side_effect=ValueError("bad signature"))
    monkeypatch.setattr(services, "handle_webhook", handle_webhook)

    rejected = client.post(url, b'{"event":"payment.captured"}', content_type="application/json")
    assert rejected.status_code == 400
    assert rejected.content == b"rejected: bad signature"
    handle_webhook.assert_called_once_with(
        b'{"event":"payment.captured"}', ""
    )

    handle_webhook.side_effect = None
    accepted = client.post(
        url,
        b"{}",
        content_type="application/json",
        HTTP_X_RAZORPAY_SIGNATURE="valid-signature",
    )
    assert accepted.status_code == 200
    assert accepted.content == b"ok"
    handle_webhook.assert_called_with(b"{}", "valid-signature")


@pytest.mark.django_db
def test_manage_companies_lists_subscriptions_for_staff(client, owner_account):
    superuser = User.objects.create_superuser(
        username="billing-admin", email="admin@example.com", password="secret"
    )
    expired_company = Company.objects.create(
        company_name="A Expired Rice",
        owner_name="Expired Owner",
        email="expired@example.com",
        mobile="9876543298",
        subscription_start=timezone.localdate() - timedelta(days=30),
        subscription_end=timezone.localdate() - timedelta(days=2),
    )
    client.force_login(superuser)

    response = client.get(reverse("billing:manage_companies"))

    assert response.status_code == 200
    rows = response.context["rows"]
    assert [row["company"] for row in rows] == [expired_company, owner_account.company]
    assert rows[0]["subscription"].status == Subscription.EXPIRED
    assert rows[0]["days_left"] == -2
    assert response.context["today"] == timezone.localdate()
    assert list(response.context["plans"]) == []


@pytest.mark.django_db
def test_extend_subscription_requires_post_and_positive_days(client, owner_account):
    superuser = User.objects.create_superuser(
        username="billing-admin", email="admin@example.com", password="secret"
    )
    subscription = Subscription.objects.create(
        company=owner_account.company,
        status=Subscription.ACTIVE,
        start_date=timezone.localdate(),
        end_date=timezone.localdate() + timedelta(days=14),
    )
    client.force_login(superuser)
    url = reverse("billing:extend_subscription", args=[owner_account.company.id])

    response = client.get(url)
    assert response.status_code == 302
    assert response.url == reverse("billing:manage_companies")
    original_end_date = subscription.end_date

    invalid = client.post(url, {"days": "0"})
    assert invalid.status_code == 302
    subscription.refresh_from_db()
    assert subscription.end_date == original_end_date


@pytest.mark.django_db
def test_manual_extension_uses_days_and_default_note_without_payment(client, owner_account):
    superuser = User.objects.create_superuser(
        username="billing-admin", email="admin@example.com", password="secret"
    )
    client.force_login(superuser)
    url = reverse("billing:extend_subscription", args=[owner_account.company.id])

    response = client.post(url, {"days": "3", "note": ""})

    subscription = Subscription.objects.get(company=owner_account.company)
    assert response.status_code == 302
    assert response.url == reverse("billing:manage_companies")
    assert subscription.end_date == timezone.localdate() + timedelta(days=17)
    assert subscription.note == "Extended manually by staff."
    assert not SubscriptionPayment.objects.filter(company=owner_account.company).exists()


@pytest.mark.django_db
def test_plan_extension_uses_plan_duration_and_records_manual_payment(client, owner_account):
    superuser = User.objects.create_superuser(
        username="billing-admin", email="admin@example.com", password="secret"
    )
    selected_plan = make_plan()
    client.force_login(superuser)
    url = reverse("billing:extend_subscription", args=[owner_account.company.id])

    client.post(
        url,
        {"days": "", "plan_code": selected_plan.code, "note": "Bank transfer"},
    )

    subscription = Subscription.objects.get(company=owner_account.company)
    payment = SubscriptionPayment.objects.get(company=owner_account.company)
    assert subscription.end_date == timezone.localdate() + timedelta(days=14 + 30)
    assert subscription.plan == selected_plan
    assert subscription.note == "Bank transfer"
    assert payment.plan == selected_plan
    assert payment.amount == selected_plan.price
    assert payment.gateway == SubscriptionPayment.MANUAL
    assert payment.status == SubscriptionPayment.PAID
    assert payment.paid_at is not None


@pytest.mark.django_db
def test_extend_subscription_ignores_unknown_plan_and_truncates_note(client, owner_account):
    superuser = User.objects.create_superuser(
        username="billing-admin", email="admin@example.com", password="secret"
    )
    client.force_login(superuser)
    url = reverse("billing:extend_subscription", args=[owner_account.company.id])

    client.post(url, {"days": "2", "plan_code": "missing", "note": "n" * 250})

    subscription = Subscription.objects.get(company=owner_account.company)
    assert subscription.end_date == timezone.localdate() + timedelta(days=16)
    assert subscription.plan is None
    assert subscription.note == "n" * 200
    assert not SubscriptionPayment.objects.filter(company=owner_account.company).exists()


def test_subscription_middleware_sets_request_state_and_short_circuits_writes(
    owner_account, monkeypatch
):
    request_factory = RequestFactory()
    downstream = Mock(return_value=HttpResponse("read"))
    middleware = SubscriptionMiddleware(downstream)

    no_company = request_factory.get("/products/")
    no_company_response = middleware(no_company)
    assert no_company.subscription is None
    assert no_company.read_only is False
    downstream.assert_called_once_with(no_company)
    assert no_company_response.content == b"read"

    subscription = SimpleNamespace(is_expired=True)
    subscription.mark_expired_if_due = Mock(return_value=subscription)
    monkeypatch.setattr(
        "billing.middleware.subscription_for", lambda _company: subscription
    )
    expired_write = request_factory.post("/products/add/")
    expired_write.company = owner_account.company
    expired_write.session = {}
    expired_write._messages = FallbackStorage(expired_write)

    blocked_response = middleware(expired_write)
    assert blocked_response.status_code == 302
    assert blocked_response.url == reverse("billing:home")
    assert expired_write.subscription is subscription
    assert expired_write.read_only is True
    downstream.assert_called_once()

    allowed_write = request_factory.post("/account/business-profile/")
    allowed_write.company = owner_account.company
    allowed_write.session = {}
    allowed_write._messages = FallbackStorage(allowed_write)
    allowed_response = middleware(allowed_write)
    assert allowed_response.content == b"read"
    assert allowed_write.read_only is True
    assert downstream.call_count == 2


def test_rz_client_builds_a_client_with_configured_credentials(monkeypatch):
    fake_razorpay = SimpleNamespace(Client=Mock(return_value="gateway-client"))
    monkeypatch.setitem(sys.modules, "razorpay", fake_razorpay)

    with override_settings(RAZORPAY_KEY_ID="key-id", RAZORPAY_KEY_SECRET="key-secret"):
        assert services._client() == "gateway-client"

    fake_razorpay.Client.assert_called_once_with(auth=("key-id", "key-secret"))


@pytest.mark.django_db
def test_seed_plans_creates_then_updates_each_starter_plan(capsys):
    call_command("seed_plans")
    assert Plan.objects.count() == len(PLANS)
    assert "Created plan:" in capsys.readouterr().out

    Plan.objects.filter(code="monthly").update(name="Renamed")
    call_command("seed_plans")
    assert Plan.objects.get(code="monthly").name == "Monthly"
    output = capsys.readouterr().out
    assert "Updated plan: Monthly" in output
    assert output.count("Updated plan:") == len(PLANS)


@pytest.mark.django_db
def test_model_string_representations_and_admin_days_left(owner_account):
    selected_plan = make_plan()
    subscription = Subscription.objects.create(
        company=owner_account.company,
        plan=selected_plan,
        status=Subscription.ACTIVE,
        start_date=timezone.localdate(),
        end_date=timezone.localdate() + timedelta(days=4),
    )
    payment = SubscriptionPayment.objects.create(
        company=owner_account.company,
        plan=selected_plan,
        amount=selected_plan.price,
        status=SubscriptionPayment.PAID,
    )

    assert str(selected_plan) == "Trader (Rs 125.50/monthly)"
    assert str(subscription) == (
        f"{owner_account.company.company_name} - active till {subscription.end_date}"
    )
    assert str(payment) == (
        f"{owner_account.company.company_name} Rs 125.50 paid"
    )
    assert billing_admin.SubscriptionAdmin.days_left(None, subscription) == 4
