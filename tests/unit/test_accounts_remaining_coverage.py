from datetime import timedelta

import pytest
from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.urls import reverse
from django.utils import timezone

from accounts import services, views
from accounts.forms import BusinessProfileForm, SignupForm
from accounts.models import PendingSignup
from accounts.validators import username_problem
from core.models import Company

User = get_user_model()


def pending_signup():
    return PendingSignup.objects.create(
        token="remaining-coverage-token",
        company_name="Coverage Traders",
        owner_name="Coverage Owner",
        email="remaining@example.com",
        mobile="9876543210",
        username="coverage.owner",
        password_hash="hashed",
        expires_at=timezone.now() + timedelta(minutes=30),
    )


def bind_pending(client, pending):
    session = client.session
    session[views.SESSION_PENDING] = pending.token
    session.save()


def signup_data(**overrides):
    data = {
        "company_name": "A Fresh Trading Co",
        "owner_name": "A Different Owner",
        "email": "fresh-account@example.com",
        "mobile": "9876543212",
        "username": "fresh.account",
        "password1": "StrongPass#2077",
        "password2": "StrongPass#2077",
    }
    data.update(overrides)
    return data


def business_data(company, **overrides):
    data = {
        "company_name": company.company_name,
        "owner_name": company.owner_name,
        "email": company.email,
        "mobile": company.mobile,
        "address": "Market Road",
        "city": "Patna",
        "state": "Bihar",
        "pincode": "811311",
        "bank_account_no": "123456789012",
        "bank_account_no_confirm": "123456789012",
        "bank_ifsc": "SBIN0001234",
        "bank_name": "State Bank",
        "invoice_prefix": "COV",
        "default_margin_percent": "5",
        "default_loading_rate_per_kg": "0",
    }
    data.update(overrides)
    return data


@pytest.mark.parametrize(
    ("field", "value", "taken_service", "taken", "expected_error"),
    [
        ("company_name", "123", "company_name_taken", False, "company_name"),
        ("company_name", "Taken Traders", "company_name_taken", True, "company_name"),
        ("email", "Taken@Example.com", "email_taken", True, "email"),
        ("mobile", "12345", "mobile_taken", False, "mobile"),
        ("mobile", "9876543210", "mobile_taken", True, "mobile"),
        ("username", "abc", "username_taken", False, "username"),
        ("username", "fresh.account", "username_taken", True, "username"),
    ],
)
@pytest.mark.django_db
def test_signup_form_rejects_identity_rules_and_taken_values(
    monkeypatch, field, value, taken_service, taken, expected_error
):
    for service_name in (
        "company_name_taken",
        "email_taken",
        "mobile_taken",
        "username_taken",
    ):
        monkeypatch.setattr(services, service_name, lambda *_args, **_kwargs: False)
    monkeypatch.setattr(
        services, taken_service, lambda *_args, **_kwargs: taken
    )
    form = SignupForm(signup_data(**{field: value}))

    assert form.is_valid() is False
    assert expected_error in form.errors


@pytest.mark.django_db
def test_signup_form_reports_password_validator_errors(monkeypatch):
    for service_name in (
        "company_name_taken",
        "email_taken",
        "mobile_taken",
        "username_taken",
    ):
        monkeypatch.setattr(services, service_name, lambda *_args, **_kwargs: False)
    form = SignupForm(signup_data(password1="123", password2="123"))

    assert form.is_valid() is False
    assert "password1" in form.errors


@pytest.mark.parametrize(
    ("value", "is_valid"),
    [
        ("", False),
        ("bad-name", False),
        ("valid.", False),
    ],
)
def test_username_problem_rejects_empty_characters_and_trailing_symbol(value, is_valid):
    assert (username_problem(value) is None) is is_valid


def test_mobile_availability_reports_invalid_number_without_lookup(monkeypatch):
    monkeypatch.setattr(
        services,
        "mobile_taken",
        lambda *_args, **_kwargs: pytest.fail("invalid numbers must not be queried"),
    )

    result = services.check_availability("mobile", "12345")

    assert result["available"] is None
    assert result["message"]


@pytest.mark.django_db
def test_business_form_rejects_another_companies_name_and_mobile(owner_account):
    other_company = Company.objects.create(
        company_name="Different Rice Co",
        owner_name="Other Owner",
        email="other-business@example.com",
        mobile="9876543299",
        subscription_start=timezone.localdate(),
        subscription_end=timezone.localdate() + timedelta(days=14),
    )
    name_form = BusinessProfileForm(
        business_data(owner_account.company, company_name=other_company.company_name),
        instance=owner_account.company,
    )
    mobile_form = BusinessProfileForm(
        business_data(owner_account.company, mobile=other_company.mobile),
        instance=owner_account.company,
    )

    assert name_form.is_valid() is False
    assert "company_name" in name_form.errors
    assert mobile_form.is_valid() is False
    assert "mobile" in mobile_form.errors


@pytest.mark.django_db
def test_business_form_rechecks_confirmation_when_account_number_is_unchanged(owner_account):
    owner_account.company.bank_account_no = "123456789012"
    owner_account.company.save(update_fields=["bank_account_no"])
    form = BusinessProfileForm(
        business_data(
            owner_account.company,
            bank_account_no_confirm="999999999999",
        ),
        instance=owner_account.company,
    )

    assert form.is_valid() is False
    assert "bank_account_no_confirm" in form.errors


@pytest.mark.django_db
def test_signup_edit_prefills_pending_account(client):
    pending = pending_signup()
    bind_pending(client, pending)

    response = client.get(reverse("accounts:signup"), {"edit": "1"})

    assert response.status_code == 200
    assert response.context["form"].initial == {
        "company_name": pending.company_name,
        "owner_name": pending.owner_name,
        "email": pending.email,
        "mobile": pending.mobile,
        "username": pending.username,
    }


@pytest.mark.django_db
def test_signup_console_delivery_keeps_code_for_verification(client, monkeypatch):
    monkeypatch.setattr(services, "send_signup_code", lambda _pending: "456789")
    monkeypatch.setattr(services, "email_backend_is_console", lambda: True)

    response = client.post(reverse("accounts:signup"), signup_data())

    assert response.status_code == 302
    assert response.url == reverse("accounts:verify")
    assert client.session[views.SESSION_DEV_CODE] == "456789"


@pytest.mark.django_db
def test_verify_success_creates_session_and_redirects(client, owner_account, monkeypatch):
    pending = pending_signup()
    bind_pending(client, pending)
    monkeypatch.setattr(
        services, "verify_signup_code", lambda *_args: (services.CODE_OK, 5)
    )
    monkeypatch.setattr(services, "signup_conflicts", lambda _pending: [])
    monkeypatch.setattr(services, "complete_signup", lambda _pending: owner_account.user)

    response = client.post(reverse("accounts:verify"), {"code": "123456"})

    assert response.status_code == 302
    assert response.url == reverse("accounts:business_profile")
    assert views.SESSION_PENDING not in client.session
    assert "_auth_user_id" in client.session


@pytest.mark.parametrize(
    ("outcome", "expected_text", "clears_dev_code"),
    [
        (services.CODE_WRONG, "not right", False),
        (services.CODE_DEAD, "Too many wrong attempts", True),
        (services.CODE_EXPIRED, "expired", True),
    ],
)
@pytest.mark.django_db
def test_verify_displays_code_failure_outcomes(
    client, monkeypatch, outcome, expected_text, clears_dev_code
):
    pending = pending_signup()
    bind_pending(client, pending)
    session = client.session
    session[views.SESSION_DEV_CODE] = "123456"
    session.save()
    monkeypatch.setattr(
        services, "verify_signup_code", lambda *_args: (outcome, 3)
    )

    response = client.post(reverse("accounts:verify"), {"code": "123456"})

    assert response.status_code == 200
    assert expected_text in str(response.context["form"].errors["code"])
    assert (views.SESSION_DEV_CODE not in client.session) is clears_dev_code


@pytest.mark.django_db
def test_resend_rate_limit_is_reported_to_user(client, monkeypatch):
    pending = pending_signup()
    bind_pending(client, pending)
    monkeypatch.setattr(
        services,
        "send_signup_code",
        lambda _pending: (_ for _ in ()).throw(services.OTPRateLimited("wait", 20)),
    )

    response = client.post(reverse("accounts:resend"))

    assert response.status_code == 302
    assert response.url == reverse("accounts:verify")


@pytest.mark.django_db
def test_signup_edit_route_redirects_to_edit_query(client):
    response = client.get(reverse("accounts:signup_edit"))

    assert response.status_code == 302
    assert response.url == reverse("accounts:signup") + "?edit=1"


@pytest.mark.django_db
def test_availability_incr_cache_miss_uses_first_hit(monkeypatch, client):
    monkeypatch.setattr(services, "client_ip", lambda _request: "192.0.2.88")
    monkeypatch.setattr(
        views.cache,
        "incr",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(ValueError("missing")),
    )
    monkeypatch.setattr(
        services,
        "check_availability",
        lambda *_args: {
            "field": "email",
            "available": True,
            "message": "",
            "suggestions": [],
        },
    )

    response = client.get(
        reverse("accounts:check"),
        {"field": "email", "value": "fresh@example.com"},
    )

    assert response.status_code == 200
    assert response.json()["available"] is True


@pytest.mark.django_db
def test_login_blocked_request_returns_rate_limit_status(client, monkeypatch):
    monkeypatch.setattr(services, "login_block_seconds", lambda *_args: 75)

    response = client.post(
        reverse("accounts:login"),
        {"username": "blocked.user", "password": "Anything#2026"},
    )

    assert response.status_code == 429


@pytest.mark.django_db
def test_login_rejects_inactive_company(client, owner_account, monkeypatch):
    owner_account.company.is_active = False
    owner_account.company.save(update_fields=["is_active"])
    monkeypatch.setattr(services, "login_block_seconds", lambda *_args: 0)

    response = client.post(
        reverse("accounts:login"),
        {"username": owner_account.user.username, "password": owner_account.password},
    )

    assert response.status_code == 200
    assert "_auth_user_id" not in client.session


@pytest.mark.django_db
def test_login_remember_option_sets_persistent_session(client, owner_account, monkeypatch):
    monkeypatch.setattr(services, "login_block_seconds", lambda *_args: 0)

    response = client.post(
        reverse("accounts:login"),
        {
            "username": owner_account.user.username,
            "password": owner_account.password,
            "remember": "on",
        },
    )

    assert response.status_code == 302
    assert client.session.get_expire_at_browser_close() is False


@pytest.mark.django_db
def test_business_profile_owner_post_saves_valid_details(client, owner_account):
    client.force_login(owner_account.user)

    response = client.post(
        reverse("accounts:business_profile"),
        business_data(owner_account.company),
    )

    assert response.status_code == 302
    owner_account.company.refresh_from_db()
    assert owner_account.company.address == "Market Road"
    assert owner_account.company.bank_account_no == "123456789012"


@pytest.mark.django_db
def test_business_profile_owner_post_renders_invalid_form(client, owner_account):
    client.force_login(owner_account.user)

    response = client.post(
        reverse("accounts:business_profile"),
        business_data(owner_account.company, invoice_prefix="INVALID PREFIX"),
    )

    assert response.status_code == 200
    assert "invoice_prefix" in response.context["form"].errors
