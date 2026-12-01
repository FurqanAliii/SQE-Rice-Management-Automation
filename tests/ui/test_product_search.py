import pytest

from core.models import Product
from tests.pages.login_page import LoginPage
from tests.pages.product_list_page import ProductListPage

pytestmark = [pytest.mark.ui, pytest.mark.django_db(transaction=True)]


def test_search_filters_products_by_rice_name(browser, live_server, owner_account):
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

    LoginPage(browser, live_server.url).load().login(
        owner_account.user.username, owner_account.password
    )
    product_page = ProductListPage(browser, live_server.url).load()
    product_page.search("basmati")

    assert product_page.product_names == ["Basmati Classic"]


def test_search_by_hsn_with_no_match_shows_no_products(browser, live_server, owner_account):
    Product.objects.create(
        company=owner_account.company,
        rice_name="Basmati Classic",
        hsn_code="10063010",
        gst_percent=5,
    )

    LoginPage(browser, live_server.url).load().login(
        owner_account.user.username, owner_account.password
    )
    product_page = ProductListPage(browser, live_server.url).load()
    product_page.search("not-a-product")

    assert product_page.product_names == []
    assert "No products found." in browser.page_source
