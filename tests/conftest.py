from datetime import timedelta
from types import SimpleNamespace

import pytest
from django.contrib.auth.models import User
from django.utils import timezone
from selenium import webdriver

from core.models import Company, UserProfile


@pytest.fixture
def browser():
    options = webdriver.ChromeOptions()
    options.add_argument("--headless=new")
    options.add_argument("--no-sandbox")
    options.add_argument("--disable-dev-shm-usage")
    options.add_argument("--window-size=1440,1000")
    options.page_load_strategy = "eager"

    driver = webdriver.Chrome(options=options)
    driver.implicitly_wait(0)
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
