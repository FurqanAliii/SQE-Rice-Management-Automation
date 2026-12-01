import pytest
from selenium.webdriver.common.by import By

from core.models import Company, Product
from tests.pages.dashboard_page import DashboardPage
from tests.pages.login_page import LoginPage
from tests.pages.product_form_page import ProductFormPage
from tests.pages.product_list_page import ProductListPage

pytestmark = [pytest.mark.ui, pytest.mark.django_db(transaction=True)]


def sign_in(browser, live_server, owner_account):
    LoginPage(browser, live_server.url).load().login(
        owner_account.user.username, owner_account.password
    )
    assert owner_account.company.company_name in DashboardPage(
        browser, live_server.url
    ).heading


def test_add_product_saves_active_product(browser, live_server, owner_account):
    sign_in(browser, live_server, owner_account)
    form = ProductFormPage(browser, live_server.url).add()
    form.save("IR-64 Premium", "10063010", "5")

    product = Product.objects.get(company=owner_account.company, rice_name="IR-64 Premium")
    assert product.hsn_code == "10063010"
    assert product.gst_percent == 5
    assert product.is_active is True
    assert "IR-64 Premium" in browser.page_source


def test_add_product_can_be_marked_inactive(browser, live_server, owner_account):
    sign_in(browser, live_server, owner_account)
    form = ProductFormPage(browser, live_server.url).add()
    form.save("Inactive Rice", "10063011", "0", active=False)

    product = Product.objects.get(company=owner_account.company, rice_name="Inactive Rice")
    assert product.is_active is False


def test_edit_product_persists_updated_fields(browser, live_server, owner_account):
    product = Product.objects.create(
        company=owner_account.company,
        rice_name="Old Product Name",
        hsn_code="10063010",
        gst_percent=5,
    )
    sign_in(browser, live_server, owner_account)
    ProductFormPage(browser, live_server.url).edit(product.id).save(
        "Updated Product", "10063020", "12", active=False
    )

    product.refresh_from_db()
    assert product.rice_name == "Updated Product"
    assert product.hsn_code == "10063020"
    assert product.gst_percent == 12
    assert product.is_active is False


def test_product_list_does_not_show_another_company_data(
    browser, live_server, owner_account
):
    other_company = Company.objects.create(
        company_name="Another Rice Traders",
        owner_name="Another Owner",
        email="another@example.com",
        mobile="9876543221",
        subscription_start=owner_account.company.subscription_start,
        subscription_end=owner_account.company.subscription_end,
    )
    Product.objects.create(
        company=other_company,
        rice_name="Secret Other Tenant Rice",
        hsn_code="99999999",
        gst_percent=5,
    )
    sign_in(browser, live_server, owner_account)

    page = ProductListPage(browser, live_server.url).load()

    assert "Secret Other Tenant Rice" not in browser.page_source
    assert page.product_names == []


def test_product_edit_cannot_access_another_company_product(
    browser, live_server, client, owner_account
):
    other_company = Company.objects.create(
        company_name="Another Rice Traders",
        owner_name="Another Owner",
        email="another@example.com",
        mobile="9876543221",
        subscription_start=owner_account.company.subscription_start,
        subscription_end=owner_account.company.subscription_end,
    )
    product = Product.objects.create(
        company=other_company,
        rice_name="Private Rice",
        hsn_code="10063010",
        gst_percent=5,
    )
    client.force_login(owner_account.user)
    assert client.get(f"/products/edit/{product.id}/").status_code == 404
    sign_in(browser, live_server, owner_account)

    browser.get(f"{live_server.url}/products/edit/{product.id}/")

    assert browser.find_elements(By.CSS_SELECTOR, "form input[name='rice_name']") == []


def test_empty_search_lists_all_company_products(browser, live_server, owner_account):
    Product.objects.create(
        company=owner_account.company,
        rice_name="Basmati Classic",
        hsn_code="10063010",
        gst_percent=5,
    )
    Product.objects.create(
        company=owner_account.company,
        rice_name="Sona Masoori",
        hsn_code="10063020",
        gst_percent=5,
    )
    sign_in(browser, live_server, owner_account)

    page = ProductListPage(browser, live_server.url).load()
    page.search("")

    assert page.product_names == ["Sona Masoori", "Basmati Classic"]
