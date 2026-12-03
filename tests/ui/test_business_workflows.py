from datetime import timedelta
from decimal import Decimal

import pytest
from selenium.webdriver.common.by import By
from selenium.webdriver.support import expected_conditions as EC
from selenium.webdriver.support.ui import WebDriverWait

from billing.models import Plan, Subscription
from core.models import Customer, Mill, Product
from tests.pages.customer_form_page import CustomerFormPage
from tests.pages.dashboard_page import DashboardPage
from tests.pages.login_page import LoginPage
from tests.pages.mill_form_page import MillFormPage
from tests.pages.product_form_page import ProductFormPage

pytestmark = [pytest.mark.ui, pytest.mark.django_db(transaction=True)]


def sign_in(browser, live_server, owner_account):
    LoginPage(browser, live_server.url).load().login(
        owner_account.user.username, owner_account.password
    )
    assert owner_account.company.company_name in DashboardPage(
        browser, live_server.url
    ).heading


def test_add_customer_creates_customer_and_opens_ledger(
    browser, live_server, owner_account
):
    sign_in(browser, live_server, owner_account)
    CustomerFormPage(browser, live_server.url).load().save(
        "New UI Customer", "9876543230"
    )

    customer = Customer.objects.get(
        company=owner_account.company, customer_name="New UI Customer"
    )
    assert customer.mobile == "9876543230"
    assert browser.current_url.endswith(f"/customers/{customer.id}/")
    assert "New UI Customer" in browser.page_source


def test_add_supplier_normalizes_mobile_and_opens_report(
    browser, live_server, owner_account
):
    sign_in(browser, live_server, owner_account)
    MillFormPage(browser, live_server.url).load().save(
        "UI Test Mill", "+91 98765 43231"
    )

    mill = Mill.objects.get(company=owner_account.company, mill_name="UI Test Mill")
    assert mill.mobile == "9876543231"
    assert browser.current_url.endswith(f"/mills/report/{mill.id}/")
    assert "UI Test Mill" in browser.page_source


def test_billing_screen_shows_trial_and_active_plan(
    browser, live_server, owner_account
):
    Plan.objects.create(
        name="Monthly",
        code="monthly-ui",
        price=Decimal("499.00"),
        duration_days=30,
        is_active=True,
    )
    sign_in(browser, live_server, owner_account)

    browser.get(f"{live_server.url}/billing/")

    assert "Your subscription" in browser.page_source
    assert "Monthly" in browser.page_source
    assert "Free trial" in browser.page_source


def test_checkout_requires_complete_business_profile(
    browser, live_server, owner_account
):
    Plan.objects.create(
        name="Monthly",
        code="monthly-profile-ui",
        price=Decimal("499.00"),
        duration_days=30,
        is_active=True,
    )
    sign_in(browser, live_server, owner_account)

    browser.get(f"{live_server.url}/billing/checkout/monthly-profile-ui/")

    assert browser.current_url.endswith("/account/business/")
    assert "Complete your business details before upgrading" in browser.page_source


def test_expired_company_can_view_but_cannot_save_new_product(
    browser, live_server, owner_account
):
    subscription = Subscription.objects.create(
        company=owner_account.company,
        status=Subscription.ACTIVE,
        start_date=owner_account.company.subscription_start,
        end_date=owner_account.company.subscription_end - timedelta(days=30),
    )
    owner_account.company.subscription_end = subscription.end_date
    owner_account.company.save(update_fields=["subscription_end"])
    sign_in(browser, live_server, owner_account)

    page = ProductFormPage(browser, live_server.url).add()
    assert "Add Product" in browser.page_source
    page.save("Expired Trial Product", "10063010", "5")

    assert browser.current_url.endswith("/billing/")
    assert not Product.objects.filter(
        company=owner_account.company, rice_name="Expired Trial Product"
    ).exists()


def test_owner_can_delete_unused_product(browser, live_server, owner_account):
    product = Product.objects.create(
        company=owner_account.company,
        rice_name="Delete Me Rice",
        hsn_code="10063010",
        gst_percent=5,
    )
    sign_in(browser, live_server, owner_account)
    browser.get(f"{live_server.url}/products/delete/{product.id}/")
    delete_url = browser.current_url
    browser.find_element(By.CSS_SELECTOR, ".panel form button[type='submit']").click()
    WebDriverWait(browser, 10).until(EC.url_changes(delete_url))

    assert not Product.objects.filter(pk=product.pk).exists()
    assert "Delete Me Rice" not in browser.page_source


def test_sale_form_explains_customer_and_stock_prerequisites(
    browser, live_server, owner_account
):
    sign_in(browser, live_server, owner_account)

    browser.get(f"{live_server.url}/sales/add/")

    assert "There is no rice in stock." in browser.page_source
    assert "Make a sale invoice" in browser.page_source


def test_purchase_form_shows_bill_and_rice_line_sections(
    browser, live_server, owner_account
):
    sign_in(browser, live_server, owner_account)

    browser.get(f"{live_server.url}/purchase/add/")

    assert "Enter a purchase bill" in browser.page_source
    assert "The mill's bill" in browser.page_source
    assert "Rice bought" in browser.page_source
