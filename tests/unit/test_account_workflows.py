from datetime import timedelta

import pytest
from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import RequestFactory
from django.utils import timezone

from accounts import services
from accounts.models import EmailOTP, PendingSignup

User = get_user_model()


def pending_signup(**overrides):
    values = {
        "token": "pending-signup-token",
        "company_name": "New Rice Traders",
        "owner_name": "New Owner",
        "email": "new-owner@example.com",
        "mobile": "9876543213",
        "username": "new.owner",
        "password_hash": "hashed-password",
        "expires_at": timezone.now() + timedelta(minutes=30),
    }
    values.update(overrides)
    return PendingSignup.objects.create(**values)


def add_otp(pending, code="123456", **overrides):
    values = {
        "email": pending.email,
        "pending": pending,
        "purpose": EmailOTP.SIGNUP,
        "code_hash": services._hash_code(pending.email, code),
        "expires_at": timezone.now() + timedelta(minutes=10),
    }
    values.update(overrides)
    return EmailOTP.objects.create(**values)


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("overrides", "usable"),
    [
        ({}, True),
        ({"expires_at": timezone.now() - timedelta(seconds=1)}, False),
        ({"completed_at": timezone.now()}, False),
    ],
)
def test_pending_signup_usable_state(overrides, usable):
    assert pending_signup(**overrides).is_usable is usable


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("field", "value", "expected"),
    [
        ("username", "fresh.trader", True),
        ("username", "SELENIUM.OWNER", False),
        ("username", "abc", None),
        ("email", "fresh@example.com", True),
        ("email", "not-an-email", None),
        ("email", "OWNER@EXAMPLE.COM", False),
        ("mobile", "9123456789", True),
        ("mobile", "+91 9876543210", False),
        ("unknown", "value", None),
    ],
)
def test_check_availability_reports_valid_taken_and_invalid_values(
    owner_account, field, value, expected
):
    result = services.check_availability(field, value)

    assert result["field"] == field
    assert result["available"] is expected
    assert isinstance(result["message"], str)


@pytest.mark.django_db
def test_create_pending_signup_hashes_password():
    pending = services.create_pending_signup({
        "company_name": "Hash Test Traders",
        "owner_name": "Hash Owner",
        "email": "hash@example.com",
        "mobile": "9876543214",
        "username": "hash.owner",
        "password1": "StrongPass#123",
    })

    assert pending.password_hash != "StrongPass#123"
    assert User.objects.count() == 0


@pytest.mark.django_db
def test_verify_signup_code_accepts_correct_code_and_closes_it():
    pending = pending_signup()
    otp = add_otp(pending)

    assert services.verify_signup_code(pending, "123456") == (
        services.CODE_OK,
        services.OTP_MAX_ATTEMPTS,
    )
    otp.refresh_from_db()
    assert otp.closed_at is not None


@pytest.mark.django_db
def test_verify_signup_code_counts_wrong_attempts():
    pending = pending_signup()
    otp = add_otp(pending)

    outcome, attempts_left = services.verify_signup_code(pending, "000000")

    assert outcome == services.CODE_WRONG
    assert attempts_left == services.OTP_MAX_ATTEMPTS - 1
    otp.refresh_from_db()
    assert otp.attempts == 1


@pytest.mark.django_db
def test_verify_signup_code_rejects_non_six_digit_code():
    pending = pending_signup()
    otp = add_otp(pending)

    outcome, _ = services.verify_signup_code(pending, "12345")

    assert outcome == services.CODE_WRONG
    otp.refresh_from_db()
    assert otp.attempts == 1


@pytest.mark.django_db
def test_verify_signup_code_expires_and_closes_code():
    pending = pending_signup()
    otp = add_otp(pending, expires_at=timezone.now() - timedelta(seconds=1))

    assert services.verify_signup_code(pending, "123456") == (services.CODE_EXPIRED, 0)
    otp.refresh_from_db()
    assert otp.closed_at is not None


@pytest.mark.django_db
def test_verify_signup_code_does_not_reuse_closed_code():
    pending = pending_signup()
    add_otp(pending, closed_at=timezone.now())

    assert services.verify_signup_code(pending, "123456") == (services.CODE_MISSING, 0)


@pytest.mark.django_db
def test_verify_signup_code_handles_missing_code():
    assert services.verify_signup_code(pending_signup(), "123456") == (
        services.CODE_MISSING,
        0,
    )


@pytest.mark.django_db
def test_verify_signup_code_closes_code_at_attempt_limit():
    pending = pending_signup()
    otp = add_otp(pending, attempts=services.OTP_MAX_ATTEMPTS - 1)

    assert services.verify_signup_code(pending, "000000") == (services.CODE_DEAD, 0)
    otp.refresh_from_db()
    assert otp.closed_at is not None
    assert otp.attempts == services.OTP_MAX_ATTEMPTS


@pytest.mark.django_db
def test_send_signup_code_stores_only_hash_and_emails_plain_code(monkeypatch):
    pending = pending_signup()
    sent = []
    monkeypatch.setattr(services, "send_mail", lambda *args, **kwargs: sent.append((args, kwargs)))

    code = services.send_signup_code(pending)

    otp = EmailOTP.objects.get(pending=pending)
    assert len(code) == 6 and code.isdigit()
    assert otp.code_hash == services._hash_code(pending.email, code)
    assert code not in otp.code_hash
    assert sent and pending.email in sent[0][0][3]


@pytest.mark.django_db
def test_send_signup_code_closes_previous_open_code(monkeypatch):
    pending = pending_signup()
    old = add_otp(pending, created_at=timezone.now() - timedelta(minutes=2))
    monkeypatch.setattr(services, "send_mail", lambda *args, **kwargs: None)

    services.send_signup_code(pending)

    old.refresh_from_db()
    assert old.closed_at is not None
    assert EmailOTP.objects.filter(pending=pending, closed_at__isnull=True).count() == 1


@pytest.mark.django_db
def test_send_signup_code_enforces_resend_cooldown():
    pending = pending_signup()
    add_otp(pending)

    with pytest.raises(services.OTPRateLimited) as error:
        services.send_signup_code(pending)

    assert error.value.wait > 0


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("identifier", "found"),
    [
        ("selenium.owner", True),
        ("OWNER@EXAMPLE.COM", True),
        ("9876543210", True),
        ("+91 9876543210", True),
        ("missing.owner", False),
        ("", False),
    ],
)
def test_users_for_identifier_supports_username_email_and_mobile(
    owner_account, identifier, found
):
    users = services.users_for_identifier(identifier)

    assert bool(users) is found
    if found:
        assert owner_account.user in users


@pytest.mark.django_db
def test_login_failures_block_identifier_and_ip():
    cache.clear()

    assert services.login_block_seconds("blocked.user", "192.0.2.10") == 0
    for _ in range(services.LOGIN_MAX_FAILURES):
        services.record_login_failure("blocked.user", "192.0.2.10")

    assert services.login_block_seconds("blocked.user", "192.0.2.10") > 0


@pytest.mark.django_db
def test_clear_login_failures_removes_identifier_block():
    cache.clear()
    for _ in range(services.LOGIN_MAX_FAILURES):
        services.record_login_failure("clear.user", "192.0.2.11")

    services.clear_login_failures("clear.user")

    assert services.login_block_seconds("clear.user", "192.0.2.12") == 0
    assert services.login_block_seconds("clear.user", "192.0.2.11") > 0


def test_client_ip_ignores_forwarded_header():
    request = RequestFactory().get(
        "/", HTTP_X_FORWARDED_FOR="203.0.113.8", REMOTE_ADDR="192.0.2.20"
    )

    assert services.client_ip(request) == "192.0.2.20"


@pytest.mark.django_db
def test_complete_signup_creates_owner_trial_and_verified_security_record():
    from accounts.models import AccountSecurity
    from django.contrib.auth.hashers import make_password

    raw_password = "StrongPass#2026"
    pending = pending_signup(password_hash=make_password(raw_password))

    user = services.complete_signup(pending)

    pending.refresh_from_db()
    assert user.check_password(raw_password)
    assert user.userprofile.role == "owner"
    assert user.userprofile.company.subscription.end_date >= timezone.localdate()
    assert pending.completed_at is not None
    assert pending.password_hash == ""
    assert AccountSecurity.objects.get(user=user).email_verified is True


@pytest.mark.django_db
def test_complete_signup_rejects_second_completion():
    pending = pending_signup(completed_at=timezone.now())

    with pytest.raises(ValueError, match="already completed"):
        services.complete_signup(pending)
