from datetime import timedelta
from types import SimpleNamespace

import pytest
from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.core.exceptions import ValidationError
from django.test import RequestFactory
from django.urls import reverse
from django.utils import timezone

from accounts import services, views
from accounts.forms import BusinessProfileForm, SignupForm
from accounts.models import AccountSecurity, EmailOTP, PendingSignup
from accounts.validators import gstin_check_digit, validate_username_rules
from core.models import UserProfile

User = get_user_model()


def make_pending(**overrides):
    values = {
        "token": "coverage-pending",
        "company_name": "Coverage Rice Traders",
        "owner_name": "Coverage Owner",
        "email": "coverage@example.com",
        "mobile": "9876543210",
        "username": "coverage.owner",
        "password_hash": "hashed",
        "expires_at": timezone.now() + timedelta(minutes=30),
    }
    values.update(overrides)
    return PendingSignup.objects.create(**values)


def make_otp(pending=None, **overrides):
    values = {
        "email": pending.email if pending else "orphan@example.com",
        "pending": pending,
        "code_hash": services._hash_code(
            pending.email if pending else "orphan@example.com", "123456"
        ),
        "expires_at": timezone.now() + timedelta(minutes=10),
    }
    values.update(overrides)
    return EmailOTP.objects.create(**values)


def valid_signup_data(**overrides):
    data = {
        "company_name": "New Coverage Traders",
        "owner_name": "Coverage Owner",
        "email": "signup@example.com",
        "mobile": "9876543211",
        "username": "signup.coverage",
        "password1": "StrongPass#2026",
        "password2": "StrongPass#2026",
    }
    data.update(overrides)
    return data


def valid_business_data(company, **overrides):
    data = {
        "company_name": company.company_name,
        "owner_name": company.owner_name,
        "email": company.email,
        "mobile": company.mobile,
        "address": "Market Road",
        "city": "Patna",
        "state": "Bihar",
        "pincode": "811311",
        "gst_number": "",
        "pan_number": "",
        "bank_account_no": "123456789012",
        "bank_account_no_confirm": "123456789012",
        "bank_ifsc": "SBIN0001234",
        "bank_name": "State Bank",
        "invoice_prefix": "SRT",
        "default_margin_percent": "10",
        "default_loading_rate_per_kg": "0.10",
    }
    data.update(overrides)
    return data


@pytest.mark.django_db
def test_account_model_display_and_lifecycle_properties():
    pending = make_pending()
    otp = make_otp(pending)
    user = User.objects.create_user(username="display-user")
    security = AccountSecurity.objects.create(user=user)

    assert str(pending) == "coverage.owner <coverage@example.com>"
    assert pending.is_expired is False
    assert pending.is_usable is True
    assert str(otp) == "signup code for coverage@example.com"
    assert otp.is_open is True
    assert str(security) == "display-user (unverified)"
    assert security.email_verified is False

    pending.expires_at = timezone.now() - timedelta(seconds=1)
    pending.completed_at = timezone.now()
    otp.closed_at = timezone.now()
    assert pending.is_expired is True
    assert pending.is_usable is False
    assert otp.is_open is False


@pytest.mark.django_db
def test_taken_checks_normalize_input_and_can_exclude_current_company(owner_account):
    assert services.username_taken(owner_account.user.username.upper())
    assert services.email_taken(owner_account.user.email.upper())
    assert services.mobile_taken(owner_account.company.mobile)
    assert services.company_name_taken(owner_account.company.company_name.upper())

    assert services.mobile_taken(
        owner_account.company.mobile, exclude_company=owner_account.company
    ) is False
    assert services.company_name_taken(
        owner_account.company.company_name, exclude_company=owner_account.company
    ) is False
    assert services.email_taken(None) is False
    assert services.company_name_taken(None) is False
    assert services.mobile_taken("not-a-number") is False


def test_suggest_usernames_skips_invalid_or_taken_and_respects_count(monkeypatch):
    monkeypatch.setattr(services.secrets, "randbelow", lambda _limit: 0)
    monkeypatch.setattr(
        services,
        "username_taken",
        lambda candidate: candidate in {"sharmarice", "rajesh.sharma"},
    )

    suggestions = services.suggest_usernames(
        "Sharma Rice Traders", "Rajesh Sharma", count=2
    )

    assert len(suggestions) == 2
    assert all(services.username_problem(name) is None for name in suggestions)
    assert "sharmarice" not in suggestions
    assert services.suggest_usernames("!!!", count=0) == []


@pytest.mark.django_db
def test_pending_lookup_and_resend_wait_include_cooldown_and_hourly_limit():
    pending = make_pending()
    assert services.pending_from_token("") is None
    assert services.pending_from_token("unknown") is None
    assert services.pending_from_token(pending.token) == pending

    now = timezone.now()
    make_otp(pending, created_at=now - timedelta(seconds=5))
    assert services.resend_wait_seconds(pending.email) > 0

    EmailOTP.objects.all().delete()
    for offset in range(services.OTP_MAX_SENDS_PER_HOUR):
        make_otp(
            pending,
            created_at=now - timedelta(minutes=20 + offset),
        )
    assert services.resend_wait_seconds(pending.email) > 0


@pytest.mark.django_db
def test_send_signup_code_hourly_cap_has_distinct_rate_limit_message():
    pending = make_pending()
    now = timezone.now()
    for offset in range(services.OTP_MAX_SENDS_PER_HOUR):
        make_otp(
            pending,
            created_at=now - timedelta(minutes=20 + offset),
        )

    with pytest.raises(services.OTPRateLimited) as error:
        services.send_signup_code(pending)

    assert error.value.wait > 0
    assert "Too many codes" in error.value.message


def test_console_mail_backend_setting(monkeypatch):
    monkeypatch.setattr(services.settings, "EMAIL_BACKEND", "django.core.mail.backends.console.EmailBackend")
    assert services.email_backend_is_console() is True
    monkeypatch.setattr(services.settings, "EMAIL_BACKEND", "django.core.mail.backends.smtp.EmailBackend")
    assert services.email_backend_is_console() is False


@pytest.mark.django_db
def test_verify_closed_code_at_attempt_limit_reports_dead():
    pending = make_pending()
    make_otp(pending, attempts=services.OTP_MAX_ATTEMPTS, closed_at=timezone.now())

    assert services.verify_signup_code(pending, "123456") == (services.CODE_DEAD, 0)


@pytest.mark.django_db
def test_verify_code_strips_separators_and_reports_remaining_attempts():
    pending = make_pending()
    otp = make_otp(pending, attempts=2)

    outcome, attempts_left = services.verify_signup_code(pending, "123 456")

    assert outcome == services.CODE_OK
    assert attempts_left == services.OTP_MAX_ATTEMPTS - 2
    otp.refresh_from_db()
    assert otp.closed_at is not None


@pytest.mark.django_db
def test_signup_conflicts_are_reported_for_taken_identity_fields(owner_account):
    pending = make_pending(
        username=owner_account.user.username,
        email=owner_account.user.email,
        mobile=owner_account.company.mobile,
        company_name=owner_account.company.company_name,
    )

    problems = services.signup_conflicts(pending)

    assert len(problems) == 4
    assert all(isinstance(problem, str) for problem in problems)
    assert services.signup_conflicts(make_pending(
        token="another-pending",
        company_name="Unused Traders",
        owner_name="Another Owner",
        email="unused@example.com",
        mobile="9876543212",
        username="unused.owner",
    )) == []


@pytest.mark.django_db
def test_purge_removes_stale_signups_and_unattached_codes_only():
    stale = make_pending(
        expires_at=timezone.now() - timedelta(days=2),
    )
    fresh = make_pending(
        token="fresh-pending",
        email="fresh@example.com",
        username="fresh.owner",
        expires_at=timezone.now() + timedelta(days=1),
    )
    make_otp(stale)
    old_unattached = make_otp(
        created_at=timezone.now() - timedelta(days=2),
    )
    recent_unattached = make_otp(
        email="recent@example.com",
        code_hash="recent-hash",
        created_at=timezone.now(),
    )

    services.purge_stale_signups()

    assert not PendingSignup.objects.filter(pk=stale.pk).exists()
    assert PendingSignup.objects.filter(pk=fresh.pk).exists()
    assert not EmailOTP.objects.filter(pk=old_unattached.pk).exists()
    assert EmailOTP.objects.filter(pk=recent_unattached.pk).exists()


@pytest.mark.django_db
def test_mobile_identifier_falls_back_to_company_for_legacy_owner(owner_account):
    profile = owner_account.user.userprofile
    profile.phone = ""
    profile.save(update_fields=["phone"])

    assert owner_account.user in services.users_for_identifier(
        f"+91 {owner_account.company.mobile}"
    )
    assert services.users_for_identifier("  ") == []
    assert owner_account.user in services.users_for_identifier(
        owner_account.user.username
    )
    assert owner_account.user in services.users_for_identifier(
        owner_account.user.username.upper()
    )


@pytest.mark.django_db
def test_login_failure_counter_recovers_when_cache_key_disappears(monkeypatch):
    cache.clear()
    original_incr = cache.incr
    calls = 0

    def incr_once_missing(key, delta=1):
        nonlocal calls
        calls += 1
        if calls == 1:
            raise ValueError("key not present")
        return original_incr(key, delta)

    monkeypatch.setattr(cache, "incr", incr_once_missing)
    services.record_login_failure("cache-recovery", "192.0.2.40")

    assert cache.get(services._throttle_keys("cache-recovery", "192.0.2.40")[0]) == 1


def test_validate_username_rules_raises_django_validation_error():
    from django.core.exceptions import ValidationError

    validate_username_rules("Valid.User")
    with pytest.raises(ValidationError) as error:
        validate_username_rules("admin")
    assert error.value.code == "username_rules"


@pytest.mark.django_db
def test_signup_form_rejects_short_or_nonletter_names_and_mismatched_password():
    form = SignupForm(valid_signup_data(company_name="!!", owner_name="!"))

    assert form.is_valid() is False
    assert "company_name" in form.errors
    assert "owner_name" in form.errors

    form = SignupForm(valid_signup_data(password2="Different#2026"))
    assert form.is_valid() is False
    assert "password2" in form.errors


@pytest.mark.django_db
@pytest.mark.django_db
def test_signup_form_normalizes_values_and_checks_password():
    form = SignupForm(
        valid_signup_data(
            company_name="  Fresh   Traders ",
            owner_name="  New   Owner ",
            email="New.Owner@EXAMPLE.COM",
            mobile="+91 98765 43212",
            username=" Fresh.Owner ",
        )
    )

    assert form.is_valid(), form.errors
    assert form.cleaned_data["company_name"] == "Fresh Traders"
    assert form.cleaned_data["owner_name"] == "New Owner"
    assert form.cleaned_data["email"] == "New.Owner@example.com"
    assert form.cleaned_data["mobile"] == "9876543212"
    assert form.cleaned_data["username"] == "fresh.owner"


@pytest.mark.django_db
def test_business_form_handles_legacy_state_and_read_only_fields(owner_account):
    owner_account.company.state = "Old Free Text State"
    owner_account.company.bank_account_no = "123456789012"

    form = BusinessProfileForm(instance=owner_account.company, read_only=True)

    assert ("Old Free Text State", "Old Free Text State") in form.fields["state"].choices
    assert form.fields["state"].initial == "Old Free Text State"
    assert form.fields["bank_account_no_confirm"].help_text
    assert all(field.disabled for field in form.fields.values())
    assert form.fields["default_loading_rate_per_kg"].required is False


@pytest.mark.django_db
def test_business_form_normalizes_valid_tax_and_bank_details(owner_account):
    first_fourteen = "10AABCS1234K1Z"
    gstin = first_fourteen + gstin_check_digit(first_fourteen)
    form = BusinessProfileForm(
        valid_business_data(
            owner_account.company,
            owner_name="  A   Rice Owner ",
            city="  New   City ",
            state="Punjab",
            gst_number=f" {gstin.lower()} ",
            pan_number="not-valid-pan",
            bank_account_no="123-456 789012",
            bank_account_no_confirm="123 456-789012",
            bank_ifsc="sbin0001234",
            invoice_prefix=" ri ",
        ),
        instance=owner_account.company,
    )

    assert form.is_valid(), form.errors
    assert form.cleaned_data["gst_number"] == gstin
    assert form.cleaned_data["pan_number"] == "AABCS1234K"
    assert form.cleaned_data["state"] == "Bihar"
    assert form.cleaned_data["bank_account_no"] == "123456789012"
    assert form.cleaned_data["bank_ifsc"] == "SBIN0001234"


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("company_name", "X"),
        ("mobile", "12345"),
        ("pincode", "011311"),
        ("gst_number", "not-a-gstin"),
        ("pan_number", "bad-pan"),
        ("bank_ifsc", "invalid"),
        ("upi_id", "not-a-handle"),
        ("invoice_prefix", "TOOLONGPREFIX"),
    ],
)
def test_business_form_rejects_invalid_profile_fields(owner_account, field, value):
    form = BusinessProfileForm(
        valid_business_data(owner_account.company, **{field: value}),
        instance=owner_account.company,
    )

    assert form.is_valid() is False
    assert field in form.errors


@pytest.mark.django_db
def test_business_form_account_confirmation_must_match(owner_account):
    form = BusinessProfileForm(
        valid_business_data(
            owner_account.company,
            bank_account_no_confirm="999999999999",
        ),
        instance=owner_account.company,
    )

    assert form.is_valid() is False
    assert "bank_account_no_confirm" in form.errors


def test_logo_cleaner_accepts_unchecked_files_and_rejects_unknown_format():
    form = BusinessProfileForm()
    existing_file = SimpleNamespace(name="existing.png")
    form.cleaned_data = {"logo": existing_file}
    assert form.clean_logo() is existing_file

    for image_format in ("PNG", "JPEG", "WEBP"):
        uploaded = SimpleNamespace(
            content_type="image/png",
            size=1,
            image=SimpleNamespace(format=image_format),
        )
        form.cleaned_data["logo"] = uploaded
        assert form.clean_logo() is uploaded

    form.cleaned_data["logo"] = SimpleNamespace(
        content_type="image/gif",
        size=1,
        image=SimpleNamespace(format="GIF"),
    )
    with pytest.raises(ValidationError):
        form.clean_logo()


@pytest.mark.django_db
def test_business_form_cleans_optional_and_bounded_values(owner_account):
    data = {
        "company_name": owner_account.company.company_name,
        "owner_name": "  A   Owner  ",
        "email": owner_account.company.email,
        "mobile": owner_account.company.mobile,
        "city": "  New   City ",
        "pincode": "",
        "gst_number": "",
        "pan_number": "",
        "bank_account_no": "",
        "bank_account_no_confirm": "",
        "bank_ifsc": "",
        "upi_id": "",
        "invoice_prefix": " ri ",
        "default_margin_percent": "0",
        "default_loading_rate_per_kg": "",
    }
    form = BusinessProfileForm(data, instance=owner_account.company)

    assert form.is_valid(), form.errors
    assert form.cleaned_data["owner_name"] == "A Owner"
    assert form.cleaned_data["city"] == "New City"
    assert form.cleaned_data["invoice_prefix"] == "RI"
    assert form.cleaned_data["default_margin_percent"] == 0
    assert form.cleaned_data["default_loading_rate_per_kg"] == 0
    form.cleaned_data["default_margin_percent"] = None
    assert form.clean_default_margin_percent() == 0


@pytest.mark.django_db
def test_business_form_rejects_large_logo_and_bad_bank_numbers(owner_account):
    class OversizedUpload:
        name = "oversized.png"
        size = 3 * 1024 * 1024
        content_type = "image/png"
        image = SimpleNamespace(format="PNG")

        def __bool__(self):
            return True

    form = BusinessProfileForm(
        {
            "company_name": owner_account.company.company_name,
            "owner_name": owner_account.company.owner_name,
            "email": owner_account.company.email,
            "mobile": owner_account.company.mobile,
            "bank_account_no": "12-34",
            "bank_account_no_confirm": "",
            "invoice_prefix": "OK",
            "default_margin_percent": "101",
            "default_loading_rate_per_kg": "-1",
        },
        instance=owner_account.company,
    )

    assert form.is_valid() is False
    assert {
        "bank_account_no",
        "default_margin_percent",
        "default_loading_rate_per_kg",
    } <= set(form.errors)
    form.cleaned_data["logo"] = OversizedUpload()
    with pytest.raises(ValidationError):
        form.clean_logo()


def test_safe_next_accepts_local_urls_and_rejects_external_hosts():
    factory = RequestFactory()
    local = factory.get("/account/login/?next=/invoices/")
    external = factory.get("/account/login/?next=https://evil.example/")
    protocol_relative = factory.get("/account/login/?next=//evil.example/")

    assert views._safe_next(local) == "/invoices/"
    assert views._safe_next(external) == ""
    assert views._safe_next(protocol_relative) == ""


@pytest.mark.django_db
def test_context_processor_omits_profile_without_company():
    from accounts.context_processors import business_profile

    assert business_profile(SimpleNamespace()) == {}
    assert business_profile(SimpleNamespace(company=SimpleNamespace()))[
        "business_profile"
    ]["complete"] is False


@pytest.mark.django_db
def test_signup_rejects_authenticated_user_and_handles_mail_exception(
    client, owner_account, monkeypatch
):
    client.force_login(owner_account.user)
    response = client.get(reverse("accounts:signup"))
    assert response.status_code == 302
    assert response.url == reverse("dashboard")

    client.logout()
    monkeypatch.setattr(services, "send_signup_code", lambda _pending: (_ for _ in ()).throw(RuntimeError()))
    response = client.post(reverse("accounts:signup"), valid_signup_data())

    assert response.status_code == 200
    assert response.context["form"].errors == {}
    assert PendingSignup.objects.filter(email="signup@example.com").exists()


@pytest.mark.django_db
def test_signup_rate_limit_still_routes_to_verification(client, monkeypatch):
    monkeypatch.setattr(
        services,
        "send_signup_code",
        lambda _pending: (_ for _ in ()).throw(services.OTPRateLimited("wait", 30)),
    )

    response = client.post(reverse("accounts:signup"), valid_signup_data())

    assert response.status_code == 302
    assert response.url == reverse("accounts:verify")
    assert views.SESSION_PENDING in client.session


@pytest.mark.django_db
def test_verify_without_pending_clears_session_and_redirects(client):
    session = client.session
    session[views.SESSION_PENDING] = "missing-token"
    session[views.SESSION_DEV_CODE] = "123456"
    session.save()

    response = client.get(reverse("accounts:verify"))

    assert response.status_code == 302
    assert response.url == reverse("accounts:signup")
    assert views.SESSION_PENDING not in client.session


@pytest.mark.django_db
def test_verify_requires_code_and_redirects_authenticated_users(client, owner_account):
    client.force_login(owner_account.user)
    response = client.get(reverse("accounts:verify"))
    assert response.status_code == 302
    assert response.url == reverse("dashboard")

    client.logout()
    pending = make_pending()
    session = client.session
    session[views.SESSION_PENDING] = pending.token
    session.save()

    response = client.post(reverse("accounts:verify"), {"code": "not a code"})

    assert response.status_code == 200
    assert response.context["form"].errors["code"]


@pytest.mark.django_db
def test_verify_handles_missing_code_and_conflicts(client, monkeypatch):
    pending = make_pending()
    session = client.session
    session[views.SESSION_PENDING] = pending.token
    session.save()

    monkeypatch.setattr(
        services, "verify_signup_code", lambda *_args: (services.CODE_MISSING, 0)
    )
    response = client.post(reverse("accounts:verify"), {"code": "123456"})
    assert response.status_code == 200
    assert response.context["form"].errors["code"]

    monkeypatch.setattr(
        services, "verify_signup_code", lambda *_args: (services.CODE_OK, 5)
    )
    monkeypatch.setattr(
        services, "signup_conflicts", lambda _pending: ["identity was taken"]
    )
    response = client.post(reverse("accounts:verify"), {"code": "123456"})
    assert response.status_code == 302
    assert response.url.endswith("?edit=1")


@pytest.mark.django_db
def test_resend_handles_missing_and_delivery_failure(client, monkeypatch):
    response = client.post(reverse("accounts:resend"))
    assert response.status_code == 302
    assert response.url == reverse("accounts:signup")

    pending = make_pending()
    session = client.session
    session[views.SESSION_PENDING] = pending.token
    session.save()
    monkeypatch.setattr(
        services, "send_signup_code", lambda _pending: (_ for _ in ()).throw(RuntimeError())
    )

    response = client.post(reverse("accounts:resend"))
    assert response.status_code == 302
    assert response.url == reverse("accounts:verify")


@pytest.mark.django_db
def test_resend_success_saves_development_code(client, monkeypatch):
    pending = make_pending()
    session = client.session
    session[views.SESSION_PENDING] = pending.token
    session.save()
    monkeypatch.setattr(services, "send_signup_code", lambda _pending: "456789")
    monkeypatch.setattr(services, "email_backend_is_console", lambda: True)

    response = client.post(reverse("accounts:resend"))

    assert response.status_code == 302
    assert response.url == reverse("accounts:verify")
    assert client.session[views.SESSION_DEV_CODE] == "456789"


@pytest.mark.django_db
def test_availability_endpoint_rate_limits_and_suggests_taken_names(client, owner_account, monkeypatch):
    cache.clear()
    monkeypatch.setattr(services, "client_ip", lambda _request: "192.0.2.50")
    for _ in range(60):
        client.get(reverse("accounts:check"), {"field": "email", "value": "new@example.com"})

    limited = client.get(reverse("accounts:check"), {"field": "email", "value": "new@example.com"})
    assert limited.status_code == 429
    assert limited.json()["available"] is None

    cache.clear()
    response = client.get(
        reverse("accounts:check"),
        {
            "field": "username",
            "value": owner_account.user.username,
            "company_name": "A Rice Business",
            "owner_name": "A Trader",
        },
    )
    assert response.status_code == 200
    assert response.json()["available"] is False
    assert response.json()["suggestions"]


@pytest.mark.django_db
def test_login_superuser_without_profile_can_sign_in(client, monkeypatch):
    admin = User.objects.create_superuser(
        username="accounts-admin", email="admin@example.com", password="StrongPass#2026"
    )
    monkeypatch.setattr(views, "authenticate", lambda *_args, **_kwargs: admin)
    monkeypatch.setattr(services, "users_for_identifier", lambda _identifier: [admin])

    response = client.post(
        reverse("accounts:login"),
        {"username": admin.username, "password": "StrongPass#2026", "next": "/reports/"},
    )

    assert response.status_code == 302
    assert response.url == "/reports/"
    assert "_auth_user_id" in client.session


@pytest.mark.django_db
def test_login_missing_profile_rejects_non_superuser(client, monkeypatch):
    user = User.objects.create_user(username="orphan-user", password="StrongPass#2026")
    monkeypatch.setattr(views, "authenticate", lambda *_args, **_kwargs: user)
    monkeypatch.setattr(services, "users_for_identifier", lambda _identifier: [user])

    response = client.post(
        reverse("accounts:login"),
        {"username": user.username, "password": "StrongPass#2026"},
    )

    assert response.status_code == 200
    assert "_auth_user_id" not in client.session


@pytest.mark.django_db
def test_login_view_redirects_authenticated_user_and_rejects_bad_form(client, owner_account):
    client.force_login(owner_account.user)
    response = client.get(reverse("accounts:login"))
    assert response.status_code == 302
    assert response.url == reverse("dashboard")

    client.logout()
    response = client.post(reverse("accounts:login"), {"username": "", "password": ""})
    assert response.status_code == 200


@pytest.mark.django_db
def test_business_profile_without_company_redirects(client):
    user = User.objects.create_user(username="unlinked-user", password="StrongPass#2026")
    client.force_login(user)

    response = client.get(reverse("accounts:business_profile"))

    assert response.status_code == 302
    assert response.url == reverse("dashboard")


@pytest.mark.django_db
def test_business_profile_edit_denied_for_staff(client, owner_account):
    staff = User.objects.create_user(username="accounts-staff", password="StrongPass#2026")
    UserProfile.objects.create(
        user=staff, company=owner_account.company, role="staff", phone="9876543212"
    )
    client.force_login(staff)

    response = client.post(
        reverse("accounts:business_profile"),
        {"company_name": "Changed Name"},
    )

    assert response.status_code == 302
    owner_account.company.refresh_from_db()
    assert owner_account.company.company_name != "Changed Name"
