from datetime import date
from types import SimpleNamespace

import pytest
from django.contrib.auth.models import AnonymousUser, User
from django.contrib.messages import get_messages
from django.contrib.messages.storage.fallback import FallbackStorage
from django.http import Http404
from django.test import RequestFactory, override_settings

from core.context_processors import asset_version
from core.middleware import CompanyMiddleware
from core.models import Company, Product, UserProfile
from core.permissions import manager_required, owner_required, role_of
from core.services import registration_service
from core.templatetags.form_tags import one_of
from core.tenancy import TenantQuerySet, company_of, tenant_object_or_404


@pytest.mark.django_db
def test_company_middleware_sets_profile_company_and_handles_anonymous_and_missing_profile():
    company = Company.objects.create(
        company_name="Middleware Co",
        owner_name="Owner",
        mobile="9876543200",
        subscription_start=date(2026, 1, 1),
        subscription_end=date(2026, 1, 31),
    )
    user = User.objects.create_user(username="middleware-user")
    profile = UserProfile.objects.create(user=user, company=company, role="owner")
    seen = []
    middleware = CompanyMiddleware(lambda request: seen.append(request) or "response")

    authenticated_request = RequestFactory().get("/")
    authenticated_request.user = user
    assert middleware(authenticated_request) == "response"
    assert authenticated_request.user_profile == profile
    assert authenticated_request.company == company

    anonymous_request = RequestFactory().get("/")
    anonymous_request.user = AnonymousUser()
    middleware(anonymous_request)
    assert anonymous_request.user_profile is None
    assert anonymous_request.company is None

    user_without_profile = User.objects.create_user(username="no-profile")
    missing_request = RequestFactory().get("/")
    missing_request.user = user_without_profile
    middleware(missing_request)
    assert missing_request.user_profile is None
    assert missing_request.company is None
    assert len(seen) == 3


@pytest.mark.django_db
def test_role_decorators_allow_owner_manager_and_superuser_but_report_denial(owner_account):
    factory = RequestFactory()
    view = lambda request: "allowed"

    manager = User.objects.create_user(username="role-manager")
    UserProfile.objects.create(user=manager, company=owner_account.company, role="manager")
    manager_request = factory.get("/")
    manager_request.user = manager
    assert role_of(manager_request) == "manager"
    assert manager_required(view)(manager_request) == "allowed"

    staff = User.objects.create_user(username="role-staff")
    denied = factory.get("/")
    denied.user = staff
    denied.user_profile = SimpleNamespace(role="staff")
    denied.session = {}
    denied._messages = FallbackStorage(denied)
    response = owner_required(view)(denied)
    assert response.status_code == 302
    assert response.url == "/"
    assert "permission" in str([message.message for message in get_messages(denied)]).lower()

    admin = User.objects.create_superuser(username="role-admin", password="secret")
    admin_request = factory.get("/")
    admin_request.user = admin
    assert owner_required(view)(admin_request) == "allowed"
    assert role_of(SimpleNamespace(user=AnonymousUser())) is None


@pytest.mark.django_db
def test_company_lookup_and_tenant_object_scoping(rice_stock):
    request = SimpleNamespace(user=SimpleNamespace(is_authenticated=True, userprofile=SimpleNamespace(
        company=rice_stock.company
    )))
    assert company_of(request) == rice_stock.company
    request.company = rice_stock.company
    assert company_of(request) == rice_stock.company

    assert Product.objects.all().for_company(None).count() == 0
    assert Product.objects.for_company(rice_stock.company).get() == rice_stock.product
    assert tenant_object_or_404(Product, request, rice_stock.product.pk) == rice_stock.product
    with pytest.raises(Http404):
        tenant_object_or_404(Product, request, rice_stock.product.pk + 100)
    with pytest.raises(Http404):
        tenant_object_or_404(Product, SimpleNamespace(user=AnonymousUser()), rice_stock.product.pk)


def test_asset_version_recomputes_in_debug_and_caches_in_production(monkeypatch):
    import core.context_processors as context

    context._cached_version = None
    with override_settings(DEBUG=True):
        debug_result = asset_version(None)
    assert debug_result["asset_version"].isdigit()

    context._cached_version = "cached"
    with override_settings(DEBUG=False):
        assert asset_version(None) == {"asset_version": "cached"}
    context._cached_version = None
    computed = []
    monkeypatch.setattr(context, "_compute_version", lambda: computed.append("version") or "123")
    with override_settings(DEBUG=False):
        assert asset_version(None) == {"asset_version": "123"}
        assert asset_version(None) == {"asset_version": "123"}
    assert computed == ["version"]
    context._cached_version = None


@pytest.mark.django_db
def test_registration_service_accepts_mapping_or_cleaned_form_and_sets_hashed_password(monkeypatch):
    called = []
    monkeypatch.setattr("billing.services.start_trial", lambda company: called.append(company.pk))
    data = {
        "company_name": "Registered Co",
        "owner_name": "A" * 200,
        "email": "register@example.com",
        "mobile": "9876543210",
        "username": "registered-owner",
        "password1": "unused",
    }

    class CleanedForm:
        cleaned_data = data

    company = registration_service.register_company(CleanedForm(), password_hash="hashed-value")
    user = User.objects.get(username="registered-owner")
    assert company.company_name == "Registered Co"
    assert user.password == "hashed-value"
    assert len(user.first_name) == 150
    assert user.userprofile.company == company
    assert user.userprofile.role == "owner"
    assert called == [company.pk]

    plain_data = {
        **data,
        "company_name": "Plain Password Co",
        "email": "plain@example.com",
        "username": "plain-password-owner",
        "password1": "a-plain-password",
    }
    plain_company = registration_service.register_company(plain_data)
    plain_user = User.objects.get(username="plain-password-owner")
    assert plain_user.check_password(plain_data["password1"])
    assert plain_user.userprofile.company == plain_company


def test_one_of_compares_complete_names_and_trims_csv_whitespace():
    assert one_of("customer", "sale_date, customer, due_date")
    assert not one_of("transport_paid_by_customer", "customer, sale_date")
