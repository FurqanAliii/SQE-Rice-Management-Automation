import pytest

from tests.pages.dashboard_page import DashboardPage
from tests.pages.login_page import LoginPage

pytestmark = [pytest.mark.ui, pytest.mark.django_db(transaction=True)]


@pytest.mark.parametrize(
    "identifier",
    ["username", "email", "mobile"],
)
def test_owner_can_log_in_and_reach_dashboard(browser, live_server, owner_account, identifier):
    login_page = LoginPage(browser, live_server.url)
    login_page.load()

    assert "Welcome back" in login_page.heading
    if identifier == "email":
        login_identifier = owner_account.user.email
    elif identifier == "mobile":
        login_identifier = owner_account.company.mobile
    else:
        login_identifier = owner_account.user.username
    login_page.login(login_identifier, owner_account.password)

    dashboard = DashboardPage(browser, live_server.url)
    assert owner_account.company.company_name in dashboard.heading


def test_invalid_password_shows_login_error(browser, live_server, owner_account):
    login_page = LoginPage(browser, live_server.url)
    login_page.load()
    login_page.login(owner_account.user.username, "incorrect-password")

    assert "Wrong username/email/mobile or password." in login_page.alert


def test_deactivated_user_cannot_log_in(browser, live_server, owner_account):
    owner_account.user.userprofile.is_active = False
    owner_account.user.userprofile.save(update_fields=["is_active"])
    login_page = LoginPage(browser, live_server.url)
    login_page.load()

    login_page.login(owner_account.user.username, owner_account.password)

    assert "Your account has been deactivated." in login_page.alert
