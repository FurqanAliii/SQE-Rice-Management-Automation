from datetime import timedelta
from decimal import Decimal
import os
from types import SimpleNamespace

import pytest
from django.contrib.auth.models import User
from django.utils import timezone
from selenium import webdriver

from core.models import Company, Mill, Product, Purchase, PurchaseItem, UserProfile


@pytest.fixture
def browser():
    options = webdriver.ChromeOptions()
    if os.getenv("SELENIUM_HEADLESS", "true").strip().lower() not in {
        "0",
        "false",
        "no",
        "off",
    }:
        options.add_argument("--headless=new")
    options.add_argument("--no-sandbox")
    options.add_argument("--disable-dev-shm-usage")
    options.add_argument("--window-size=1440,1000")
    options.page_load_strategy = "eager"

    driver = webdriver.Chrome(options=options)
    driver.implicitly_wait(2)
    try:
        yield driver
    finally:
        driver.quit()


@pytest.fixture
def owner_account(db):
    today = timezone.localdate()
    company = Company.objects.create(
        company_name="Selenium Rice Traders",
        owner_name="Test Owner",
        email="owner@example.com",
        mobile="9876543210",
        subscription_start=today,
        subscription_end=today + timedelta(days=14),
    )
    user = User.objects.create_user(
        username="selenium.owner",
        email="owner@example.com",
        first_name="Test Owner",
        password="TestPass#2026",
    )
    UserProfile.objects.create(
        user=user,
        company=company,
        role="owner",
        phone=company.mobile,
    )
    return SimpleNamespace(company=company, user=user, password="TestPass#2026")


@pytest.fixture
def rice_stock(db):
    today = timezone.localdate()
    company = Company.objects.create(
        company_name="Stock Test Traders",
        owner_name="Stock Owner",
        email="stock@example.com",
        mobile="9876543211",
        invoice_prefix="RICE",
        subscription_start=today,
        subscription_end=today + timedelta(days=14),
    )
    mill = Mill.objects.create(
        company=company,
        mill_name="Test Rice Mill",
        mobile="9876543212",
    )
    product = Product.objects.create(
        company=company,
        rice_name="Basmati",
        hsn_code="10063010",
        gst_percent=5,
    )
    purchase = Purchase.objects.create(
        company=company,
        mill=mill,
        invoice_no="MILL-001",
        purchase_date=today,
        total_amount=Decimal("52500.00"),
        taxable_amount=Decimal("50000.00"),
        cgst_amount=Decimal("1250.00"),
        sgst_amount=Decimal("1250.00"),
    )
    lot = PurchaseItem.objects.create(
        purchase=purchase,
        product=product,
        bag_weight=50,
        bag_count=10,
        purchase_price=Decimal("100.00"),
        gst_percent=Decimal("5.00"),
    )
    return SimpleNamespace(
        company=company,
        mill=mill,
        product=product,
        purchase=purchase,
        lot=lot,
    )
