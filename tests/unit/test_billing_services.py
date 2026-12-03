import json
from datetime import timedelta
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from django.test import override_settings
from django.utils import timezone

from billing import services
from billing.middleware import SubscriptionMiddleware
from billing.models import Plan, Subscription, SubscriptionPayment


def plan(**overrides):
    values = {
        "name": "Trader",
        "code": "trader",
        "price": Decimal("499.00"),
        "duration_days": 30,
        "features": "Sales\nInventory\n",
    }
    values.update(overrides)
    return Plan.objects.create(**values)


@pytest.mark.django_db
@override_settings(TRIAL_DAYS=21)
def test_start_trial_uses_configured_duration_and_syncs_company(owner_account):
    subscription = services.start_trial(owner_account.company)

    assert subscription.status == Subscription.TRIAL
    assert subscription.end_date == timezone.localdate() + timedelta(days=21)
    owner_account.company.refresh_from_db()
    assert owner_account.company.subscription_end == subscription.end_date


@pytest.mark.django_db
def test_start_trial_is_idempotent(owner_account):
    first = services.start_trial(owner_account.company, days=8)
    second = services.start_trial(owner_account.company, days=30)

    assert second.pk == first.pk
    assert second.end_date == first.end_date


@pytest.mark.django_db
def test_start_trial_accepts_explicit_duration(owner_account):
    subscription = services.start_trial(owner_account.company, days=5)

    assert subscription.end_date == timezone.localdate() + timedelta(days=5)


@pytest.mark.django_db
def test_subscription_for_returns_existing_subscription(owner_account):
    existing = services.start_trial(owner_account.company)

    assert services.subscription_for(owner_account.company).pk == existing.pk


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("end_offset", "expected_status"),
    [(3, Subscription.ACTIVE), (-1, Subscription.EXPIRED)],
)
def test_subscription_for_migrates_legacy_company_dates(
    owner_account, end_offset, expected_status
):
    company = owner_account.company
    company.subscription_start = timezone.localdate() - timedelta(days=10)
    company.subscription_end = timezone.localdate() + timedelta(days=end_offset)
    company.save(update_fields=["subscription_start", "subscription_end"])

    subscription = services.subscription_for(company)

    assert subscription.status == expected_status
    assert "old Company subscription dates" in subscription.note


@pytest.mark.django_db
def test_activate_paid_plan_extends_early_and_marks_payment_paid(owner_account):
    subscription = services.start_trial(owner_account.company, days=5)
    subscription.end_date = timezone.localdate() + timedelta(days=5)
    subscription.save(update_fields=["end_date"])
    paid_plan = plan(duration_days=30)
    payment = SubscriptionPayment.objects.create(
        company=owner_account.company,
        plan=paid_plan,
        amount=paid_plan.price,
        gateway=SubscriptionPayment.MANUAL,
    )

    result = services.activate_paid_plan(owner_account.company, paid_plan, payment=payment)

    payment.refresh_from_db()
    assert result.end_date == timezone.localdate() + timedelta(days=35)
    assert result.plan_id == paid_plan.id
    assert payment.status == SubscriptionPayment.PAID
    assert payment.paid_at is not None


@pytest.mark.django_db
def test_activate_paid_plan_after_expiry_starts_from_today(owner_account):
    subscription = Subscription.objects.create(
        company=owner_account.company,
        status=Subscription.EXPIRED,
        start_date=timezone.localdate() - timedelta(days=40),
        end_date=timezone.localdate() - timedelta(days=10),
    )
    paid_plan = plan(duration_days=14)

    result = services.activate_paid_plan(owner_account.company, paid_plan)

    assert result.end_date == timezone.localdate() + timedelta(days=14)
    assert result.status == Subscription.ACTIVE
    assert subscription.pk == result.pk


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("status", "offset", "expired", "running", "in_trial"),
    [
        (Subscription.TRIAL, 3, False, True, True),
        (Subscription.ACTIVE, 3, False, True, False),
        (Subscription.CANCELLED, 3, True, False, False),
        (Subscription.ACTIVE, -1, True, False, False),
    ],
)
def test_subscription_state_properties(
    owner_account, status, offset, expired, running, in_trial
):
    subscription = Subscription(
        company=owner_account.company,
        status=status,
        start_date=timezone.localdate(),
        end_date=timezone.localdate() + timedelta(days=offset),
    )

    assert subscription.is_expired is expired
    assert subscription.is_running is running
    assert subscription.in_trial is in_trial


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("status", "offset", "expected"),
    [
        (Subscription.ACTIVE, 7, True),
        (Subscription.ACTIVE, 8, False),
        (Subscription.EXPIRED, -1, False),
    ],
)
def test_subscription_warning_boundary(owner_account, status, offset, expected):
    subscription = Subscription(
        company=owner_account.company,
        status=status,
        start_date=timezone.localdate(),
        end_date=timezone.localdate() + timedelta(days=offset),
    )

    assert subscription.needs_warning is expected


@pytest.mark.django_db
def test_mark_expired_only_changes_trial_or_active_subscriptions(owner_account):
    subscription = Subscription.objects.create(
        company=owner_account.company,
        status=Subscription.ACTIVE,
        start_date=timezone.localdate() - timedelta(days=5),
        end_date=timezone.localdate() - timedelta(days=1),
    )

    subscription.mark_expired_if_due()

    assert subscription.status == Subscription.EXPIRED


@pytest.mark.django_db
@pytest.mark.parametrize("features, expected", [("Sales\nStock\n", ["Sales", "Stock"]), (" \n ", [])])
def test_plan_feature_list_strips_empty_lines(features, expected):
    assert plan(features=features).feature_list() == expected


@pytest.mark.django_db
@override_settings(RAZORPAY_KEY_ID="", RAZORPAY_KEY_SECRET="")
def test_create_order_records_manual_payment_without_gateway(owner_account):
    selected_plan = plan()

    payment, order_id = services.create_order(owner_account.company, selected_plan)

    assert order_id == ""
    assert payment.gateway == SubscriptionPayment.MANUAL
    assert payment.status == SubscriptionPayment.CREATED
    assert payment.amount == selected_plan.price


@pytest.mark.django_db
@override_settings(RAZORPAY_KEY_ID="key", RAZORPAY_KEY_SECRET="secret")
def test_create_order_sends_amount_in_paise_and_saves_gateway_id(owner_account, monkeypatch):
    selected_plan = plan(price=Decimal("125.50"))
    client = Mock()
    client.order.create.return_value = {"id": "order_123"}
    monkeypatch.setattr(services, "_client", lambda: client)

    payment, order_id = services.create_order(owner_account.company, selected_plan)

    assert order_id == "order_123"
    assert payment.gateway == SubscriptionPayment.RAZORPAY
    assert payment.razorpay_order_id == order_id
    assert client.order.create.call_args.args[0]["amount"] == 12550


@pytest.mark.django_db
@override_settings(RAZORPAY_KEY_ID="key", RAZORPAY_KEY_SECRET="secret")
def test_confirm_payment_rejects_unknown_order(owner_account, monkeypatch):
    monkeypatch.setattr(services, "_client", lambda: Mock())

    with pytest.raises(ValueError, match="Unknown payment order"):
        services.confirm_payment(owner_account.company, "missing", "pay", "sig")


@pytest.mark.django_db
@override_settings(RAZORPAY_KEY_ID="key", RAZORPAY_KEY_SECRET="secret")
def test_confirm_payment_marks_bad_signature_as_failed(owner_account, monkeypatch):
    selected_plan = plan()
    payment = SubscriptionPayment.objects.create(
        company=owner_account.company,
        plan=selected_plan,
        amount=selected_plan.price,
        razorpay_order_id="order_bad",
    )
    client = Mock()
    client.utility.verify_payment_signature.side_effect = ValueError("invalid signature")
    monkeypatch.setattr(services, "_client", lambda: client)

    with pytest.raises(ValueError, match="could not be verified"):
        services.confirm_payment(owner_account.company, "order_bad", "pay_bad", "bad")

    payment.refresh_from_db()
    assert payment.status == SubscriptionPayment.FAILED
    assert payment.failure_reason == "invalid signature"


@pytest.mark.django_db
@override_settings(RAZORPAY_KEY_ID="key", RAZORPAY_KEY_SECRET="secret")
def test_confirm_payment_verifies_and_activates_plan(owner_account, monkeypatch):
    selected_plan = plan(duration_days=45)
    payment = SubscriptionPayment.objects.create(
        company=owner_account.company,
        plan=selected_plan,
        amount=selected_plan.price,
        razorpay_order_id="order_good",
    )
    client = Mock()
    monkeypatch.setattr(services, "_client", lambda: client)

    subscription = services.confirm_payment(
        owner_account.company, "order_good", "pay_good", "signature"
    )

    payment.refresh_from_db()
    assert payment.status == SubscriptionPayment.PAID
    assert payment.razorpay_payment_id == "pay_good"
    assert subscription.plan_id == selected_plan.id
    assert subscription.end_date >= timezone.localdate() + timedelta(days=45)


@pytest.mark.django_db
@override_settings(RAZORPAY_KEY_ID="key", RAZORPAY_KEY_SECRET="secret")
def test_confirm_payment_is_idempotent_after_paid(owner_account, monkeypatch):
    selected_plan = plan()
    payment = SubscriptionPayment.objects.create(
        company=owner_account.company,
        plan=selected_plan,
        amount=selected_plan.price,
        status=SubscriptionPayment.PAID,
        razorpay_order_id="order_paid",
    )
    existing = services.start_trial(owner_account.company, days=9)
    client = Mock()
    monkeypatch.setattr(services, "_client", lambda: client)

    result = services.confirm_payment(
        owner_account.company, "order_paid", "pay_again", "signature"
    )

    assert result.pk == existing.pk
    client.utility.verify_payment_signature.assert_not_called()
    payment.refresh_from_db()
    assert payment.status == SubscriptionPayment.PAID


@pytest.mark.django_db
@override_settings(RAZORPAY_WEBHOOK_SECRET="")
def test_webhook_requires_configured_secret(owner_account):
    with pytest.raises(ValueError, match="No webhook secret"):
        services.handle_webhook(b"{}", "signature")


@pytest.mark.django_db
@override_settings(RAZORPAY_WEBHOOK_SECRET="webhook-secret")
def test_webhook_ignores_unrelated_event(monkeypatch):
    client = Mock()
    monkeypatch.setattr(services, "_client", lambda: client)
    body = json.dumps({"event": "payment.failed"}).encode()

    result = services.handle_webhook(body, "signature")

    assert result is None
    client.utility.verify_webhook_signature.assert_called_once()


@pytest.mark.django_db
@override_settings(
    RAZORPAY_WEBHOOK_SECRET="webhook-secret",
    RAZORPAY_KEY_ID="key",
    RAZORPAY_KEY_SECRET="secret",
)
def test_webhook_activates_matching_payment(owner_account, monkeypatch):
    selected_plan = plan(duration_days=20)
    payment = SubscriptionPayment.objects.create(
        company=owner_account.company,
        plan=selected_plan,
        amount=selected_plan.price,
        razorpay_order_id="webhook-order",
    )
    client = Mock()
    monkeypatch.setattr(services, "_client", lambda: client)
    body = json.dumps({
        "event": "payment.captured",
        "payload": {"payment": {"entity": {
            "id": "webhook-payment",
            "order_id": "webhook-order",
        }}},
    }).encode()

    subscription = services.handle_webhook(body, "signature")

    payment.refresh_from_db()
    assert payment.razorpay_payment_id == "webhook-payment"
    assert payment.status == SubscriptionPayment.PAID
    assert subscription.plan_id == selected_plan.id


@pytest.mark.django_db
@override_settings(RAZORPAY_WEBHOOK_SECRET="webhook-secret")
def test_webhook_ignores_unknown_order(monkeypatch):
    monkeypatch.setattr(services, "_client", lambda: Mock())
    body = json.dumps({
        "event": "order.paid",
        "payload": {"payment": {"entity": {"order_id": "unknown"}}},
    }).encode()

    assert services.handle_webhook(body, "signature") is None


@pytest.mark.django_db
@override_settings(RAZORPAY_WEBHOOK_SECRET="webhook-secret")
def test_webhook_does_not_activate_already_paid_payment(owner_account, monkeypatch):
    selected_plan = plan()
    SubscriptionPayment.objects.create(
        company=owner_account.company,
        plan=selected_plan,
        amount=selected_plan.price,
        status=SubscriptionPayment.PAID,
        razorpay_order_id="already-paid",
    )
    client = Mock()
    monkeypatch.setattr(services, "_client", lambda: client)
    body = json.dumps({
        "event": "payment.captured",
        "payload": {"payment": {"entity": {"order_id": "already-paid"}}},
    }).encode()

    assert services.handle_webhook(body, "signature") is None


@pytest.mark.parametrize(
    ("method", "path", "expected"),
    [
        ("GET", "/products/", False),
        ("POST", "/billing/", False),
        ("POST", "/products/add/", True),
    ],
)
def test_subscription_middleware_write_classification(method, path, expected):
    request = SimpleNamespace(method=method, path=path)
    middleware = SubscriptionMiddleware(lambda _request: None)

    assert middleware._is_write(request) is expected
